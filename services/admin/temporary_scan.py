"""Read-only inventory of build scratch space. Never run code from a scanned tree."""
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sqlite3
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workstation_paths import layout, load, Layout
from host_metrics import atomic_json, read_json
from process_occupancy import References, mark_directory
from directory_coverage import Coverage, PROTECTED, INHERITED, PARTIAL_PARENT
from workstation import database
from temporary_scope import (DEPENDENCIES, GROUPS, STAGING, AVOID, file_type, safe_name,
                             RECOVERY_DIRS, boundary_type, summary_group, visible_file)

MAX_ROWS = 2400
MAX_ENTRIES = 6000000
MAX_CANDIDATES = 65536
PER_DIRECTORY = 12288
SENSITIVE = {'backup', 'backups', 'uploads', 'postgres', 'pgdata', 'private', 'rollback',
             'current', 'previous', 'secrets', 'storage', '.env'}
PROJECT = {'go.mod', 'package.json', 'pyproject.toml', 'Cargo.toml', 'Makefile', 'src', 'source'}
DANGEROUS = ('.dump', '.sqlite', '.sqlite3', '.db', '.part', '.bak', '.pem', '.key', '.patch', '.diff')
DAY = 86400


@contextmanager
def directory(path):
    """Pin every component, including ancestors, without resolving symlinks."""
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('目录无效')
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open('/', flags)
    try:
        for part in path.parts[1:]:
            nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


def fingerprint(st):
    return [st.st_dev, st.st_ino, st.st_uid, st.st_mtime_ns]


def children(path, warnings, coverage=None):
    try:
        with directory(path) as fd, os.scandir(fd) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    yield path / entry.name
    except FileNotFoundError:
        return
    except OSError as exc:
        if not (isinstance(exc, PermissionError) and coverage and coverage.boundary(path)):
            warnings.add('部分目录不可读或路径已变化')
            if isinstance(coverage, Coverage):
                coverage.scope_gap(path, exc)


def extra_mount(data, path, mounts):
    # The data root may itself be on a separate filesystem. Do not cross mounts below it.
    if isinstance(data, Layout):
        key = data.scope(path)
        if not key:
            return True
        data = getattr(data,key)
    return any(a!=data and a.is_relative_to(data) and a in mounts for a in (path,*path.parents))


def discover(data, projects, warnings, plan=None, extra=None, mounts=(), coverage=None):
    """Select bounded resources. Reuse the same parent list for event observation."""
    from temporary_scope import candidate, ENVIRONMENTS, safe_directory, AVOID
    env = layout(data)
    build, work = env.build, env.workspace
    found = {}
    plan = {} if plan is None else plan
    project_roots = {Path(k) for k, v in projects.items() if v.get('category')=='project'}
    def listing(p, mode):
        if extra_mount(data,p,mounts):
            warnings.add('已跳过额外挂载路径')
            return ()
        plan.setdefault(p,set()).add(mode)
        return children(p, warnings, coverage)
    def enroll(p,kind):
        if kind and p not in project_roots:
            found.setdefault(p,kind)
    def group(p,mode):
        for child in listing(p,mode):
            enroll(child,candidate(child.name,mode))
    def area(p,mode):
        for sub in listing(p,mode):
            name = sub.name
            if not safe_directory(name) or name.lower() in AVOID:
                continue
            if name in GROUPS:
                group(sub,'release' if name=='releases' else 'artifact')
            elif name in ('tmp','temp'):
                enroll(sub,'artifact')
            elif mode=='runtime' and (name in ENVIRONMENTS or
                     any(k.startswith(str(sub)+'/') for k in projects) or
                     re.fullmatch(r'[A-Za-z][\w-]*-\d+',name)):
                area(sub,'environment')
            else:
                enroll(sub,candidate(name,mode))
    group(build,'build')
    for repo in listing(env.worktrees,'repositories'):
        if safe_directory(repo.name):
            group(repo,'tree')
    for app in listing(env.runtime,'apps'):
        if (app == build or app.name.startswith(('.', 'home-build-')) or
                not safe_directory(app.name) or app.name.lower() in AVOID):
            continue
        area(app,'runtime')
    # Include workspace roots even before a checkout has appeared in the source backup catalog.
    parents = {work,work/'X'}
    for key, info in projects.items():
        p = Path(key)
        if ('..' in p.parts or not p.is_absolute() or p in (work,env.runtime,work/'X')
                or not (p.is_relative_to(work) or p.is_relative_to(env.runtime))
                or p.is_relative_to(build) or not all(n=='.runtime' or safe_directory(n) for n in env.relative(p).parts)):
            continue
        category = info.get('category')
        if category in ('tree','copy','release'):
            # A catalogued copy directly below /data/workspace used to be lost to the depth filter.
            found[p] = 'copy' if category=='copy' else 'tree'
        if category=='project' and p.is_relative_to(work):
            parents.add(p.parent)
            for folder in (p,p/'backend',p/'web-admin'):
                for q in listing(folder,'project'):
                    if q.name=='.runtime':
                        group(q,'sandbox')
                    elif q.name in ('tmp','temp','test-results','playwright-report','test-reports',
                                  'screenshots','verification','preview-artifacts'):
                        enroll(q,'artifact')
                    else:
                        enroll(q,candidate(q.name,'project'))
    for top in (work,work/'X'):
        for p in listing(top,'workspace'):
            if (not p.name.startswith('.') and safe_directory(p.name) and p not in project_roots and
                    (p.name.lower().endswith('workspace') or p.parent==work and p.name!='X')):
                parents.add(p)
    for parent in sorted(parents):
        for p in listing(parent,'workspace' if parent==work else 'sibling'):
            if p.name=='.runtime':
                group(p,'sandbox')
            elif p.name in GROUPS:
                group(p,'release' if p.name=='releases' else 'artifact')
            elif p.name in ('tmp','temp'):
                enroll(p,'artifact')
            else:
                enroll(p,candidate(p.name,'sibling'))
    # Recovery material remains outside the directory inventory and all cleanup authority.
    # Only unfinished file metadata under the documented project / run / rollback layout is observed.
    for project in listing(env.migrations,'migrations'):
        if not safe_name(project.name):
            continue
        for run in listing(project,'archive-project'):
            if not safe_name(run.name) or not re.match(r'^[0-9]{8}-[0-9]{6}[-_]',run.name):
                continue
            for p in listing(run,'archive-run'):
                if p.name in RECOVERY_DIRS:
                    listing(p,'recovery')
    for p, mode in (extra or {}).items():
        group(p,mode)
    return found


def scheduler_key(data, path, directory_stat, receipt_stat):
    """Normalize the project receipt. Never equate a reusable Framework slot with a job."""
    key = data.get('scheduler_job_id') or data.get('job_id') or data.get('scheduler')
    if 'xdocker_job_id' not in data:
        return key
    scheduled = data['xdocker_job_id']
    slot = data.get('task_id')
    execution = data.get('execution_id')
    digest = data.get('source_sha256', '')
    if (not isinstance(scheduled, str) or not re.fullmatch('[a-f0-9]{32}', scheduled)
            or (key and key != scheduled) or data.get('path') != str(path)
            or not isinstance(slot, str) or not re.fullmatch('[a-f0-9]{64}', slot)
            or path.name != 'job.'+slot or data.get('uid') != os.getuid()
            or not isinstance(execution, str) or str(uuid.UUID(execution)) != execution
            or not isinstance(digest, str) or not re.fullmatch('(?:[a-f0-9]{64})?', digest)
            or directory_stat.st_uid != os.getuid() or directory_stat.st_mode & 0o077
            or receipt_stat.st_nlink != 1 or receipt_stat.st_mode & 0o077 or receipt_stat.st_size > 4096
            or data.get('identity') != f'{directory_stat.st_dev}:{directory_stat.st_ino}'):
        raise ValueError('Framework 回执与目录身份不匹配')
    return scheduled


def receipt_metadata(fd, path, details=None):
    for name in ('.xdocker-receipt.json', '.home-task.json'):
        try:
            file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            continue
        except OSError:
            return None, '回执不可读'
        try:
            with os.fdopen(file, 'rb') as stream:
                st = os.fstat(file)
                if not stat.S_ISREG(st.st_mode) or st.st_size > 1024*1024 or st.st_uid != os.getuid():
                    return None, '回执无效'
                value = json.loads(stream.read(1024*1024+1))
            if not isinstance(value, dict):
                raise ValueError
            location = value.get('destination') if name.startswith('.xdocker') else (
                value.get('path') or value.get('workspace') or value.get('root'))
            wrong_user = value.get('uid', os.getuid()) != os.getuid()
            if location != str(path) or wrong_user:
                if details is not None:
                    # Keep the policy blocker. Never publish paths from an unverified receipt.
                    details['receiptMismatch'] = ('both' if wrong_user and location != str(path) else
                                                  'owner' if wrong_user else 'path')
                return None, '回执路径或属主不符'
            key = scheduler_key(value, path, os.fstat(fd), st)
            return dict(key=key, project=value.get('project'), framework='xdocker_job_id' in value,
                        source_recorded=bool(value.get('source_sha256')), purpose=value.get('purpose')), ''
        except (ValueError, OSError, RecursionError):
            return None, '回执格式无效'
    return None, ''


def receipt(fd, path, jobs, details=None):
    meta, error = receipt_metadata(fd, path, details)
    if not meta:
        return None, error
    job = jobs.get(meta['key']) if isinstance(meta['key'], str) else None
    if not job or job['project'] != meta['project']:
        return None, '缺少匹配的调度记录'
    return job, ''


def mountpoints():
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        yield Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4]))


def references(docker, warnings, data=None):
    """Only return local references. Never store process arguments, units or Docker JSON."""
    scopes = layout(data).scopes() if data is not None else None
    refs = References(scopes)
    mounts = set()
    def mark(value, kind):
        if value and value.startswith('/'):
            refs[Path(value.removesuffix(' (deleted)'))].add(kind)
    try:
        for path in mountpoints():
            mounts.add(path)
            mark(str(path), '挂载点')
    except OSError:
        raise RuntimeError('无法核对挂载点')
    refs.scan(warnings)
    if docker:
        try:
            from docker_api import Docker, DockerError
            for container in Docker().request('GET', '/containers/json?all=true', timeout=5):
                for mount in container.get('Mounts', []):
                    target = mount.get('Source')
                    mark(target, '容器挂载')
                    names = container.get('Names') or [str(container.get('Id',''))[:12]]
                    label = str(names[0]).lstrip('/')[:100]
                    if label:
                        mark(target,'容器 '+label+('（运行中）' if container.get('State')=='running' else '（保留挂载）'))
        except (OSError, DockerError, ValueError):
            warnings.add('容器挂载核对未完成')
    else:
        warnings.add('当前节点未核对容器挂载')
    for flags in ([], ['--user']):
        try:
            cmd = ['systemctl', *flags, 'show', '--no-pager', '--property=WorkingDirectory,ExecStart,RootDirectory,EnvironmentFiles', '*.service']
            out = subprocess.run(cmd, capture_output=True, timeout=6, check=True).stdout.decode(errors='replace')
            pattern = '(?:'+'|'.join(map(re.escape, refs.scopes))+r')[^\s;{}",]+'
            for item in re.findall(pattern, out):
                mark(item, '服务引用')
        except (OSError, subprocess.SubprocessError):
            warnings.add('部分服务引用核对未完成')
    return refs, mounts


def add_references(rows, refs):
    by_path = {Path(row['path']): row for row in rows}
    for p, row in by_path.items():
        mark_directory(refs, p, row)
    for p, reasons in refs.items():
        for ancestor in (p, *p.parents):
            if ancestor in by_path:
                by_path[ancestor]['risks'].update(reasons)
    for p, row in by_path.items():
        for parent in p.parents:
            if '容器挂载' in refs.get(parent, ()):
                row['risks'].add('上级容器挂载')
            if parent in by_path:
                row['risks'].update(by_path[parent]['risks'] & {
                    '运行中', '进程引用', '服务引用', '容器挂载', '外部软链', '挂载点'})
                if '扫描不完整' in by_path[parent]['risks'] and '扫描不完整' not in row['risks']:
                    row['risks'].add(PARTIAL_PARENT)
                if PROTECTED in by_path[parent]['risks'] and PROTECTED not in row['risks']:
                    row['risks'].add(INHERITED)
            row['risks'].update(r for r in refs.get(parent, ()) if r.startswith('容器 '))
        users = sorted(r for r in row['risks'] if r.startswith(('容器 ','进程 PID ','服务 ')))
        if users:
            row['holders'] = users[:20]
            row['holderCount'] = len(users)
            row['risks'].difference_update(users)


def classify(row, now):
    risks = row['risks']
    job = row['job']
    if row['kind'] == 'release':
        risks.add('发布与回退目录')
    if row.get('git'):
        info = row['git']
        if info.get('changed'):
            risks.add('有本地修改或未跟踪文件')
        if info.get('ahead'):
            risks.add('存在未确认推送的提交')
        risks.add('Git 工作区需核实合并与忽略文件')
    if job and (not job['ended'] or job['status'] in ('running', 'waiting')):
        risks.add('运行中')
    row['reviewAt'] = None
    if job and job['ended']:
        days = 7 if row['kind'] == 'artifact' else (0 if job['status'] == 'done' else 1)
        row['reviewAt'] = max(job['ended'], row['modified']) + days*DAY
        if row['reviewAt'] > now:
            risks.add('仍在保留期')
    if row['kind'] == 'dependency' and not job and '扫描不完整' in risks:
        risks.add('依赖内容未核实')
    row['status'] = 'hold' if risks else 'review'
    row['risks'] = sorted(risks) or (['核实交付与恢复需要'] if job else ['缺少任务归属，需人工核实'])
    if row['kind'] in ('tree', 'copy') and not row['git']:
        row['status'] = 'hold'
        row['risks'] = sorted(risks | {'工作区需核实独有代码'})


class Inventory:
    def __init__(self, data, projects, jobs, refs, mounts, warnings, extra=None, track=False, previous=None):
        self.projects, self.jobs = projects, jobs
        self.refs, self.mounts, self.warnings = refs, mounts, warnings
        self.plan, self.files, self.track = {}, [], track
        self.omitted = {}
        self.boundaries = set()
        self.data, self.file_gaps, self.file_counts = data, set(), defaultdict(int)
        self.coverage, self.previous = Coverage(data, warnings), previous
        self.found = discover(data, projects, warnings, self.plan, extra, mounts, self.coverage)
        self.rows, self.links = [], set()
        self.entries = 0
        self.deadline = time.monotonic()+420

    def gap(self,path,reason):
        self.file_gaps.add(reason)
        if len(self.omitted)<32:
            self.omitted[str(path)] = reason

    def remember(self, p, st, category, row=None):
        if not self.track or not category or not visible_file(p):
            return
        if len(self.files) >= MAX_CANDIDATES:
            self.gap(row['path'] if row else p.parent,'文件明细已达单次上限，目录占用另计')
            return
        key = row['id'] if row else ''
        if self.file_counts[key or str(p.parent)] >= PER_DIRECTORY:
            self.gap(row['path'] if row else p.parent,'超过单目录文件明细上限')
            return
        self.file_counts[key or str(p.parent)] += 1
        self.files.append((str(p), category, fingerprint(st), st.st_blocks*512, key))

    def loose_files(self):
        # Standalone files have no directory-level authority. Record their metadata only.
        for p,modes in list(self.plan.items()):
            if any(parent in self.found for parent in (p,*p.parents)):
                continue
            try:
                with directory(p) as fd, os.scandir(fd) as entries:
                    if not p.is_relative_to(layout(self.data).migrations):
                        self.boundaries.add(str(p))
                    for f in entries:
                        k = boundary_type(f.name,modes)
                        if k and f.is_file(follow_symlinks=False):
                            self.remember(p/f.name,f.stat(follow_symlinks=False),k)
            except (FileNotFoundError,NotADirectoryError):
                continue
            except OSError as exc:
                if not (isinstance(exc, PermissionError) and self.coverage.boundary(p)):
                    self.coverage.scope_gap(p, exc)
                    self.gap(p,'部分范围无法核对散落文件')

    def run(self):
        if self.track:
            self.loose_files()
        for p in sorted(self.found):
            if any(a in self.found for a in p.parents):
                continue
            if extra_mount(self.data,p,self.mounts):
                self.warnings.add('已跳过额外挂载路径')
                continue
            try:
                with directory(p) as fd:
                    self.walk(p, fd, None, 0)
            except OSError as exc:
                if isinstance(exc, PermissionError) and self.coverage.boundary(p):
                    continue
                self.warnings.add('部分资源无权读取或已消失')
                self.coverage.scope_gap(p, exc)
                self.gap(p,'目录无权读取或已消失')
        for row in self.rows:
            if row['job'] and row['job']['status'] in ('waiting', 'running'):
                row['risks'].add('运行中')
            if row['kind'] == 'tree':
                row['risks'].add('工作树需核实使用者')
        inspection = self.coverage.finish(self.rows, self.previous)
        add_references(self.rows, self.refs)
        inspection['inherited'] = sum(INHERITED in r['risks'] for r in self.rows)
        inspection['parentUnknown'] = sum(PARTIAL_PARENT in r['risks'] for r in self.rows)
        now = int(time.time())
        for row in self.rows:
            classify(row, now)
        result = dict(revision=uuid.uuid4().hex, at=now, rows=self.rows, warnings=sorted(self.warnings),
                      directoryCheck=inspection)
        if isinstance(self.refs, References):
            result['occupancy'] = dict(self.refs.summary, held=sum(bool(r.get('processCount')) for r in self.rows))
        return result

    def walk(self, p, fd, parent, depth, concealed=False, dedicated=False, group=None):
        st = os.fstat(fd)
        kind = self.found.get(p)
        if not kind and p.name in DEPENDENCIES and parent['kind'] != 'dependency':
            kind = 'dependency'
        row = parent
        if kind:
            if len(self.rows) >= MAX_ROWS:
                raise RuntimeError('目录数量超过上限')
            key = hashlib.sha256(os.fsencode(p)).hexdigest()[:24]
            info = self.projects.get(str(p), {})
            meta = {k: info.get(k) for k in ('branch','head','changed','ahead','incomplete')} if info else None
            details = {}
            job, error = receipt(fd, p, self.jobs, details) if kind in ('artifact', 'job') else (None, '')
            row = dict(id=key, path=str(p), kind=kind, identity=fingerprint(st), size=0,
                       owner=st.st_uid, modified=int(st.st_mtime), job=job, git=meta,
                       parent=parent['id'] if parent else '', risks=set(), **details)
            if error:
                row['risks'].add(error)
            self.rows.append(row)
        risks = row['risks']
        lower = p.name.lower()
        # Classify at the directory boundary once, not once for every file of a large dependency.
        section = summary_group(lower)
        group = 'business' if 'business' in (section,group) else group or section
        if group=='business':
            risks.add('含业务数据或附件暂存区')
        elif group=='source':
            risks.add('含源码、文档或样例资源')
        elif group=='environment':
            risks.add('含依赖缓存或浏览器环境')
        elif group=='delivery':
            risks.add('含构建交付文件')
        concealed = (concealed or bool(group) or lower in AVOID-STAGING or lower in DEPENDENCIES or lower in
                     {'backups','backup','rollback','snapshots','keys','.git','vendor','bin','plugins',
                      '.cache','media','database','image','images','build-cache','official-registry-blobs'}
                     or not safe_name(p.name))
        # Only a dedicated output area may classify a generic JSON or document as a report.
        # Business and imported service logs are counted without exposing individual filenames.
        if lower=='logs' and (depth>1 or row['kind'] not in ('job','artifact')):
            concealed = True
        if lower in ('order','orders','payments','paid','billing','customer','customers','tenants','accounts'):
            concealed = True
        dedicated = (dedicated or lower in STAGING-{'logs'} or (kind=='artifact' and not parent))
        if lower in ('src','source','backend','web-admin','srcs'):
            dedicated = False
        if lower=='logs':
            dedicated = False
        if kind and (lower in {'backup','backups','rollback'} or re.search(
                r'(?i)(?:^|[-_.])(?:auto)?(?:backup|rollback|migration|upgrade)(?:[-_.]|$)',lower)):
            row['backupEvidence'] = True
            risks.add('需核实备份验收和恢复安排')
        if kind and (lower.startswith('.xdocker-isolated-') or lower in ('data','instance','config')):
            row['reserved'] = True
        total, newest = st.st_blocks*512, int(st.st_mtime)
        if st.st_uid != os.getuid():
            risks.add('属主不同')
        with os.scandir(fd) as entries:
            for entry in entries:
                self.entries += 1
                if self.entries > MAX_ENTRIES or (self.entries % 512 == 0 and time.monotonic() > self.deadline):
                    raise RuntimeError('盘点超过资源上限')
                name = entry.name
                try:
                    s = entry.stat(follow_symlinks=False)
                    newest = max(newest, int(s.st_mtime))
                    if s.st_uid != os.getuid():
                        risks.add('属主不同')
                    if name == '.git':
                        risks.add('含 Git 元数据')
                        if kind == 'copy' and stat.S_ISREG(s.st_mode):
                            row['kind'] = 'tree'
                    if name.endswith('.part'):
                        row['partialModified'] = max(row.get('partialModified',0),int(s.st_mtime))
                    if name in ('backup','backups','rollback') or name.endswith(('.bak','.dump')):
                        row['backupEvidence'] = True
                    if name in SENSITIVE or name.endswith(DANGEROUS) or name.startswith('.env.'):
                        risks.add('含数据、配置或回退线索')
                    if row['kind'] != 'dependency' and (name in PROJECT or name.endswith(('.go','.ts','.vue','.py','.rs','.java','.js'))):
                        risks.add('含源码线索')
                    if stat.S_ISLNK(s.st_mode):
                        row['links'] = row.get('links',0)+1
                        raw = os.readlink(name, dir_fd=fd)
                        target = Path(os.path.normpath(p/raw))
                        if not target.is_relative_to(row['path']):
                            self.refs[target].add('外部软链')
                        total += s.st_blocks*512
                    elif stat.S_ISDIR(s.st_mode):
                        child = p/name
                        if s.st_dev != st.st_dev or child in self.mounts or depth >= 64:
                            self.coverage.gap(row,'depth' if depth>=64 else 'mount')
                            continue
                        try:
                            nxt = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=fd)
                        except PermissionError:
                            if self.coverage.boundary(child, row, s):
                                continue
                            raise
                        try:
                            if not os.path.samestat(os.fstat(nxt), s):
                                self.coverage.gap(row,'changed')
                                continue
                            size, mtime = self.walk(child, nxt, row, depth+1, concealed, dedicated, group)
                            total += size
                            newest = max(newest, mtime)
                        finally:
                            os.close(nxt)
                    else:
                        if stat.S_ISREG(s.st_mode):
                            private_area = concealed or not safe_name(name)
                            category = None if private_area else file_type(name,dedicated)
                            if category:
                                self.remember(p/name,s,category,row)
                            label = ('protected' if private_area or name.endswith(DANGEROUS) and not category
                                     else category or 'other')
                            if group:
                                catalog = row.setdefault('protectedGroups',{}).setdefault(group,[0,0])
                                catalog[0] += 1
                                catalog[1] += s.st_blocks*512
                            summary = row.setdefault('files',{}).setdefault(label,[0,0])
                            summary[0] += 1
                            summary[1] += s.st_blocks*512
                        else:
                            risks.add('含特殊文件')
                        if s.st_nlink > 1:
                            risks.add('含硬链接')
                            inode = (s.st_dev, s.st_ino)
                            if inode in self.links:
                                continue
                            self.links.add(inode)
                        total += s.st_blocks*512
                except OSError as exc:
                    self.coverage.gap(row,'changed' if isinstance(exc,FileNotFoundError)
                                      else 'permission' if isinstance(exc,PermissionError) else 'error')
                    if self.track and not concealed and name in STAGING:
                        self.gap(p/name,'输出目录不可读或已变化')
        if fingerprint(os.fstat(fd)) != fingerprint(st):
            self.coverage.gap(row,'changed')
        if kind:
            row.update(size=total, modified=newest)
            if parent:
                parent['risks'].update(risks)
                parent['risks'].add('包含独立资源')
        return total, newest


def collect(root, data, docker, operations=False, inspection=False):
    import temporary_tracking as tracking
    from temporary_scope import configured
    started = time.time_ns()
    warnings = set()
    try:
        extra = configured(root,data)
    except (OSError,ValueError,TypeError):
        extra = {}
        warnings.add('自定义盘点范围未加载，需检查节点配置')
    from powerx_evidence import collect_registered
    try:
        if operations and not inspection:
            from resource_leases import current_job, finish_jobs
            task = current_job(root)
            if task['project'] != 'XDocker' or task['source'] != 'inventory':
                raise ValueError('未取得盘点任务授权')
            base = layout(data).build
            finish_jobs(root, base)
            if layout(data).runtime == Path('/data/runtime'):
                warnings.update(collect_registered(root, base))
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        operations = False
        warnings.add('调度身份或制品版本核对未完成，已暂停回收')
    try:
        source = read_json(root.parent/'source-protection/report.json', 32*1024*1024)
        projects = {p['dir']: p for p in source['projects']}
    except (OSError, ValueError, KeyError, TypeError):
        projects = {}
        source = {}
        warnings.add('源码盘点不可用，工作树范围可能不完整')
    with database(root) as db:
        jobs = {r['id']: dict(r) for r in db.execute('SELECT id,project,status,ended FROM jobs')}
    refs, mounts = references(docker, warnings, data)
    try:
        previous = read_json(root/'temporary.json').get('directoryCheck')
    except (OSError,ValueError,AttributeError):
        previous = None
    scanner = Inventory(data, projects, jobs, refs, mounts, warnings, extra, track=True, previous=previous)
    result = scanner.run()
    result['environmentRevision'] = layout(data).revision
    result['sourceAt'] = source.get('scanned')
    try:
        tracking.reconcile(root,scanner,result,started)
    except tracking.ERRORS:
        result['warnings'].append('历史追踪未完成，暂停回收并保留上次明细')
    if inspection:
        from reclaim import scan_managed
        try:
            scan_managed(root, layout(data).build, result, result['at'])
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
            result['warnings'].append('托管目录核对未完成，继续保留')
    elif operations:
        from reclaim import process
        try:
            process(root, layout(data).build, result, docker)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
            result['warnings'].append('回收核验未完成，请检查处理记录')
    result['directoryExpected'] = True
    atomic_json(root/'temporary.json', result)
    # Publication is independent of reclaim. A failed audit must neither repeat an operation
    # nor invalidate a successful inventory. The UI only enables actions on a matching version.
    try:
        from directory_report import publish
        publish(root, scanner, result, source, extra)
    except Exception as exc:
        print('XD_DIRECTORY_REPORT_FAILED', type(exc).__name__, file=sys.stderr, flush=True)


if __name__ == '__main__':
    os.nice(15)
    collect(Path(sys.argv[1]), load(Path(sys.argv[1])), sys.argv[2] == 'docker',
            operations=sys.argv[3:] == ['--operations'], inspection=sys.argv[3:] == ['--inspect'])
