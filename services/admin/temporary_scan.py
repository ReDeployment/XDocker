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
from host_metrics import atomic_json, read_json
from workstation import database

MAX_ROWS = 2400
MAX_ENTRIES = 4000000
DEPENDENCIES = {'node_modules', '.venv', 'venv', 'go-build', 'gocache'}
EXCLUDE = {'go-cache', 'powerx-core', 'go-mod', '.pnpm-store', 'node_modules', 'shared', 'cache'}
SENSITIVE = {'backup', 'backups', 'uploads', 'postgres', 'pgdata', 'private', 'rollback',
             'current', 'previous', 'secrets', 'storage', '.env'}
PROJECT = {'go.mod', 'package.json', 'pyproject.toml', 'Cargo.toml', 'Makefile', 'src', 'source'}
GROUPS = {'artifacts', 'preview-artifacts', 'release-artifacts', 'releases', 'verification'}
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


def children(path, warnings):
    try:
        with directory(path) as fd, os.scandir(fd) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    yield path / entry.name
    except FileNotFoundError:
        return
    except OSError:
        warnings.add('部分目录不可读或路径已变化')


def discover(data, projects, warnings):
    """Select resource boundaries, not arbitrary parents of deployments or databases."""
    build = data/'runtime'/('home-build-'+str(os.getuid()))
    work = data/'workspace'
    found = {}
    for p in children(build, warnings):
        if p.name in EXCLUDE:
            continue
        found[p] = ('artifact' if p.name.startswith(('artifacts-', 'release.')) else 'job')
    for repo in children(data/'worktrees', warnings):
        for p in children(repo, warnings):
            found[p] = 'tree'
    for app in children(data/'runtime', warnings):
        if app == build or app.name.startswith('.') or app.name.startswith('home-build-'):
            continue
        for sub in children(app, warnings):
            if sub.name in GROUPS:
                groups = [sub]
            elif sub.name in {'dev', 'home', 'test', 'stage'} or any(
                    str(sub)+'/' in key for key in projects):
                groups = [p for p in children(sub, warnings) if p.name in GROUPS]
            else:
                continue
            for group in groups:
                for p in children(group, warnings):
                    found[p] = 'release' if group.name == 'releases' else 'artifact'
    for key, info in projects.items():
        p = Path(key)
        if '..' in p.parts or p in (work, data/'runtime') or len(p.parts) < len(data.parts)+3:
            continue
        if not (p.is_relative_to(work) or p.is_relative_to(data/'runtime')):
            continue
        if p.is_relative_to(build) or not p.is_absolute():
            continue
        category = info.get('category')
        if category in ('tree', 'copy', 'release'):
            found[p] = 'tree' if category != 'copy' else 'copy'
        if category == 'project' and p.is_relative_to(work):
            for f in ('tmp', 'backend/tmp', 'web-admin/test-results', 'test-results', 'playwright-report'):
                q = p/f
                try:
                    with directory(q):
                        found[q] = 'artifact'
                except (FileNotFoundError, NotADirectoryError):
                    pass
                except OSError:
                    warnings.add('部分项目测试目录不可读')
    # Include siblings of registered checkouts, even if Git metadata is absent.
    parents = {work} | {Path(k).parent for k in projects if Path(k).is_relative_to(work)
                        and projects[k].get('category') == 'project'}
    for parent in sorted(parents):
        for p in children(parent, warnings):
            if p.name.startswith('.') and re.search(r'-(build|test|verify|audit|retirement|authoring)[.-]', p.name):
                found.setdefault(p, 'copy')
            elif p.name == 'artifacts':
                for q in children(p, warnings):
                    found.setdefault(q, 'artifact')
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


def receipt_metadata(fd, path):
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
            if location != str(path) or value.get('uid', os.getuid()) != os.getuid():
                return None, '回执路径或属主不符'
            key = scheduler_key(value, path, os.fstat(fd), st)
            return dict(key=key, project=value.get('project'), framework='xdocker_job_id' in value,
                        source_recorded=bool(value.get('source_sha256')), purpose=value.get('purpose')), ''
        except (ValueError, OSError, RecursionError):
            return None, '回执格式无效'
    return None, ''


def receipt(fd, path, jobs):
    meta, error = receipt_metadata(fd, path)
    if not meta:
        return None, error
    job = jobs.get(meta['key']) if isinstance(meta['key'], str) else None
    if not job or job['project'] != meta['project']:
        return None, '缺少匹配的调度记录'
    return job, ''


def references(docker, warnings):
    """Only return local references. Never store process arguments, units or Docker JSON."""
    refs = defaultdict(set)
    mounts = set()
    def mark(value, kind):
        if value and value.startswith('/'):
            refs[Path(value.removesuffix(' (deleted)'))].add(kind)
    try:
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            name = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4])
            mounts.add(Path(name))
            mark(name, '挂载点')
    except OSError:
        raise RuntimeError('无法核对挂载点')
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal() or proc.name == str(os.getpid()):
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            for link in (proc/'cwd', proc/'exe', *(proc/'fd').iterdir()):
                try:
                    mark(os.readlink(link), '进程引用')
                except FileNotFoundError:
                    continue
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            warnings.add('部分同用户进程不可见')
    if docker:
        try:
            from docker_api import Docker, DockerError
            for container in Docker().request('GET', '/containers/json?all=true', timeout=5):
                for mount in container.get('Mounts', []):
                    mark(mount.get('Source'), '容器挂载')
        except (OSError, DockerError, ValueError):
            warnings.add('容器挂载核对未完成')
    else:
        warnings.add('当前节点未核对容器挂载')
    for flags in ([], ['--user']):
        try:
            cmd = ['systemctl', *flags, 'show', '--no-pager', '--property=WorkingDirectory,ExecStart,RootDirectory,EnvironmentFiles', '*.service']
            out = subprocess.run(cmd, capture_output=True, timeout=6, check=True).stdout.decode(errors='replace')
            for item in re.findall(r'/data/[^\s;{}",]+', out):
                mark(item, '服务引用')
        except (OSError, subprocess.SubprocessError):
            warnings.add('部分服务引用核对未完成')
    return refs, mounts


def add_references(rows, refs):
    by_path = {Path(row['path']): row for row in rows}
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
                    '运行中', '进程引用', '服务引用', '容器挂载', '外部软链', '挂载点', '扫描不完整'})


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
    def __init__(self, data, projects, jobs, refs, mounts, warnings):
        self.projects, self.jobs = projects, jobs
        self.refs, self.mounts, self.warnings = refs, mounts, warnings
        self.found = discover(data, projects, warnings)
        self.rows, self.links = [], set()
        self.entries = 0
        self.deadline = time.monotonic()+420

    def run(self):
        for p in sorted(self.found):
            if any(a in self.found for a in p.parents):
                continue
            if p in self.mounts or any(a in self.mounts and a != Path('/data') and a != Path('/')
                                       for a in p.parents):
                self.warnings.add('已跳过额外挂载路径')
                continue
            try:
                with directory(p) as fd:
                    self.walk(p, fd, None, 0)
            except OSError:
                self.warnings.add('部分资源无权读取或已消失')
        for row in self.rows:
            if row['job'] and row['job']['status'] in ('waiting', 'running'):
                row['risks'].add('运行中')
            if row['kind'] == 'tree':
                row['risks'].add('工作树需核实使用者')
        add_references(self.rows, self.refs)
        now = int(time.time())
        for row in self.rows:
            classify(row, now)
        return dict(revision=uuid.uuid4().hex, at=now, rows=self.rows, warnings=sorted(self.warnings))

    def walk(self, p, fd, parent, depth):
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
            job, error = receipt(fd, p, self.jobs) if kind in ('artifact', 'job') else (None, '')
            row = dict(id=key, path=str(p), kind=kind, identity=fingerprint(st), size=0,
                       owner=st.st_uid, modified=int(st.st_mtime), job=job, git=meta,
                       parent=parent['id'] if parent else '', risks=set())
            if error:
                row['risks'].add(error)
            self.rows.append(row)
        risks = row['risks']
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
                        raw = os.readlink(name, dir_fd=fd)
                        target = Path(os.path.normpath(p/raw))
                        if not target.is_relative_to(row['path']):
                            self.refs[target].add('外部软链')
                        total += s.st_blocks*512
                    elif stat.S_ISDIR(s.st_mode):
                        child = p/name
                        if s.st_dev != st.st_dev or child in self.mounts or depth >= 64:
                            risks.add('扫描不完整')
                            continue
                        nxt = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=fd)
                        try:
                            if not os.path.samestat(os.fstat(nxt), s):
                                risks.add('扫描不完整')
                                continue
                            size, mtime = self.walk(child, nxt, row, depth+1)
                            total += size
                            newest = max(newest, mtime)
                        finally:
                            os.close(nxt)
                    else:
                        if s.st_nlink > 1:
                            risks.add('含硬链接')
                            inode = (s.st_dev, s.st_ino)
                            if inode in self.links:
                                continue
                            self.links.add(inode)
                        total += s.st_blocks*512
                except OSError:
                    risks.add('扫描不完整')
        if fingerprint(os.fstat(fd)) != fingerprint(st):
            risks.add('扫描不完整')
        if kind:
            row.update(size=total, modified=newest)
            if parent:
                parent['risks'].update(risks)
                parent['risks'].add('包含独立资源')
        return total, newest


def collect(root, data, docker, operations=False):
    warnings = set()
    from powerx_evidence import collect_registered
    try:
        if operations:
            from resource_leases import current_job, finish_jobs
            task = current_job(root)
            if task['project'] != 'XDocker' or task['source'] != 'inventory':
                raise ValueError('未取得盘点任务授权')
            base = data/'runtime'/('home-build-'+str(os.getuid()))
            finish_jobs(root, base)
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
    refs, mounts = references(docker, warnings)
    result = Inventory(data, projects, jobs, refs, mounts, warnings).run()
    result['sourceAt'] = source.get('scanned')
    if operations:
        from reclaim import process
        try:
            process(root, data/'runtime'/('home-build-'+str(os.getuid())), result, docker)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
            result['warnings'].append('回收核验未完成，请检查处理记录')
    atomic_json(root/'temporary.json', result)


if __name__ == '__main__':
    os.nice(15)
    collect(Path(sys.argv[1]), Path('/data'), sys.argv[2] == 'docker', sys.argv[3:] == ['--operations'])
