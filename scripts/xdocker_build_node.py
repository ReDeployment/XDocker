"""Linux node side of xdocker-build. Called over SSH or an explicit local profile."""
from contextlib import closing
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess as sp
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
NODE_CONFIG = Path.home()/'.config/xdocker/build-node.json'
RUNNER = REPO/'scripts/workstation-run.py'
PROTOCOL = 'xdocker-build/1'
sys.path.insert(0,str(REPO/'services/admin'))
from workstation import CGROOT, KINDS, block, latest, policy
from build_config import locations as node_locations, private, read_config
from docker_api import Docker, DockerError
import resource_leases as leases


def require(condition, message):
    if not condition:
        raise ValueError(message)


def locations():
    return node_locations(NODE_CONFIG)


def status(params):
    verb,fmt = params[:2]
    state,root = locations()
    with closing(sqlite3.connect((state/'usage.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        if verb=='jobs':
            limit,project = params[2:]
            require(1 <= int(limit) <= 100, '无效条数')
            rows = list(map(dict, db.execute("""SELECT id,project,source,kind,status,reason,created,started,
                ended,code,rd,wr,cpu,peak FROM jobs WHERE ?='' OR project=?
                ORDER BY ended IS NULL DESC,rowid DESC LIMIT ?""",(project,project,int(limit)))))
            if fmt=='json':
                print(json.dumps(rows,ensure_ascii=False))
            else:
                print('ID            PROJECT  SOURCE  KIND  STATUS  EXIT  REASON')
                for r in rows:
                    print(r['id'][:12],r['project'],r['source'],r['kind'],r['status'],
                          '-' if r['code'] is None else r['code'],r['reason'] or '')
            return 0
        p,sample = policy(db), latest(db)
        rule = read_config(db)['node']
    now = int(time.time())
    limits = sp.check_output(['systemctl','--user','show','xdockerwork.slice',
                              '-p','CPUQuotaPerSecUSec','-p','MemoryMax'],text=True,timeout=8)
    budget = dict(line.split('=',1) for line in limits.splitlines())
    reasons = {k:block(k,sample,p,now) for k in KINDS}
    for k in KINDS:
        if not rule['enabled']:
            reasons[k] = '构建节点已暂停接收新任务'
        elif k not in rule['kinds']:
            reasons[k] = '节点未开放该类型'
    ok = bool(rule['enabled'] and sample and sample.get('ready') and 0 <= now-sample['at'] <= 60
              and sample.get('boot')==Path('/proc/sys/kernel/random/boot_id').read_text().strip()
              and RUNNER.is_file() and shutil.which('systemd-run')
              and budget.get('CPUQuotaPerSecUSec') not in ('infinity',None)
              and budget.get('MemoryMax','').isdigit() and int(budget['MemoryMax']) <= 32*1024**3)
    data = dict(protocol=PROTOCOL,hostname=socket.gethostname(),user=os.getuid(),runtime=str(root),
                available=shutil.disk_usage(root).free,ready=ok,sample_at=sample.get('at'),
                limits=budget,blocked=reasons,node=rule)
    if fmt=='json':
        print(json.dumps(data,ensure_ascii=False))
    else:
        print(f"{data['hostname']}  uid={data['user']}  runtime={root}  available={data['available']//2**30} GiB")
        print('scheduler=' + ('ready' if ok else 'unavailable'), *limits.splitlines())
        for kind,reason in reasons.items():
            if reason:
                print(kind,reason)
    return 0 if ok else 1


def read_header(stream, maximum):
    line = stream.readline(maximum+1)
    require(line.endswith(b'\n') and len(line)<=maximum,'快照头无效或传输中断')
    return line


def metadata(stream, project, kind, source):
    m = json.loads(read_header(stream,131072))
    require(isinstance(m,dict) and (m['project'],m['kind'],m['source'])==(project,kind,source),
            '任务身份不符')
    require(isinstance(m.get('task',''),str) and len(m.get('task',''))<=80, '任务名无效')
    require(isinstance(m['command'],list) and m['command'] and m['command'][0]
            and all(isinstance(x,str) and '\0' not in x for x in m['command']), '命令参数无效')
    require(type(m['files']) is int and 1 <= m['files'] <= 100000 and
            type(m['size']) is int and 0 <= m['size'] <= 512*1024**2, '快照超出限制')
    require(re.fullmatch(r'(working@)?[0-9a-f]{40,64}',m['revision'])
            and re.fullmatch('[0-9a-f]{64}',m['sha256']) and isinstance(m['branch'],str),
            '缺少源码标识')
    scope = Path(m['scope'])
    require(not scope.is_absolute() and '..' not in scope.parts and str(scope)==m['scope'], '非法子目录')
    return m


def unpack(stream, meta, src):
    sha = hashlib.sha256()
    total = 0
    scope = Path(meta['scope'])
    with gzip.GzipFile(fileobj=stream,mode='rb') as archive:
        for _ in range(meta['files']):
            record = read_header(archive,32768)
            sha.update(record)
            name,executable,size,digest = json.loads(record)
            path = Path(name)
            require(not path.is_absolute() and name==str(path) and '..' not in path.parts and
                    scope in path.parents and '.git' not in path.parts and '\\' not in name and
                    all(ord(c)>=32 for c in name), '非法快照路径')
            require(type(size) is int and 0 <= size <= meta['size']-total and type(executable) is bool,
                    '快照文件大小或权限无效')
            target = src/path
            target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            file_hash = hashlib.sha256()
            with target.open('xb') as out:
                while size:
                    chunk = archive.read(min(size,1024*1024))
                    require(chunk,'文件传输不完整')
                    size -= len(chunk)
                    total += len(chunk)
                    file_hash.update(chunk)
                    out.write(chunk)
            require(file_hash.hexdigest()==digest,'源码摘要不符')
            if executable:
                target.chmod(0o700)
        require(not archive.read(1) and total==meta['size'] and sha.hexdigest()==meta['sha256'],
                '清单摘要或快照大小不符')


def referenced(job, group):
    # Only remove our private workspace after all foreground descendants have left.
    owners = {os.getpid(),os.getppid()}
    if set(map(int,(group/'cgroup.procs').read_text().split())) - owners:
        return True
    if any(Path(row.split()[4]).is_relative_to(job) for row in Path('/proc/self/mountinfo').read_text().splitlines()):
        return True
    if Path('/var/run/docker.sock').exists():
        containers = Docker().request('GET','/containers/json?all=true',timeout=4)
        if any(Path(m.get('Source','')).is_relative_to(job) for c in containers for m in c.get('Mounts',[])):
            return True
    for root in (Path.home()/'.config/systemd/user',Path('/etc/systemd/system')):
        if not root.exists():
            continue
        for unit in root.rglob('*'):
            if unit.is_symlink() and unit.resolve().is_relative_to(job):
                return True
            if unit.suffix in ('.service','.conf','.mount') and unit.is_file() and os.access(unit,os.R_OK):
                if os.fsencode(job) in unit.read_bytes():
                    return True
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal() or int(proc.name) in owners:
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            for link in [proc/'cwd',proc/'exe',*(proc/'fd').iterdir()]:
                try:
                    if Path(os.readlink(link)).is_relative_to(job):
                        return True
                except (FileNotFoundError,ProcessLookupError):
                    continue
        except (PermissionError,FileNotFoundError,ProcessLookupError):
            continue
    return False


def workspace(root, layout):
    if layout == 'standard':
        return Path(tempfile.mkdtemp(prefix='job.', dir=root))
    require(layout == 'short', '未知产物目录格式')
    for _ in range(64):
        suffix = secrets.token_hex(4)
        job = root/('job.'+suffix)
        if os.path.lexists(root/('artifacts-'+suffix)):
            continue
        try:
            job.mkdir(mode=0o700)
        except FileExistsError:
            continue
        return job
    raise ValueError('无法分配唯一的八位任务目录')


def export(job, receipt):
    output = job/'output'
    private(output)
    if not any(output.iterdir()):
        return
    items = []
    for path in sorted(output.rglob('*')):
        require(not path.is_symlink(),'产物包含符号链接')
        if path.is_dir():
            continue
        require(path.is_file() and path.stat().st_nlink==1,'产物包含特殊文件或硬链接')
        with path.open('rb') as f:
            sha = hashlib.file_digest(f,'sha256').hexdigest()
        items.append(dict(path=str(path.relative_to(output)),size=path.stat().st_size,sha256=sha))
    short = receipt.get('layout') == 'short'
    suffix = job.name.removeprefix('job.') if short else receipt['job_id']
    require(not short or re.fullmatch('[0-9a-f]{8}',suffix), '任务目录标识无效')
    dest = job.parent/('artifacts-'+suffix)
    require(not os.path.lexists(dest),'目标产物目录已存在')
    with (output/'.xdocker-receipt.json').open('x') as f:
        json.dump(dict(receipt,artifacts=items,destination=str(dest)),f,ensure_ascii=False)
    output.rename(dest)
    print('XDocker artifacts:',dest,file=sys.stderr,flush=True)
    if short:
        # Existing PowerX development switch checks both this marker and the job suffix.
        print('Home artifacts:',dest,file=sys.stderr,flush=True)
    return dest


def observe_outputs(state,path,receipt,kind='job'):
    # This journal never authorizes deletion. A failed observation cannot undo an export or a retirement.
    import temporary_tracking as tracking
    try:
        if kind=='retired':
            tracking.finish_job(state,path,receipt['job_id'])
        else:
            tracking.capture_job(state,path,receipt['job_id'],receipt['project'],kind=kind)
    except tracking.ERRORS as exc:
        print('文件追踪未完成，保留任务登记',type(exc).__name__,file=sys.stderr,flush=True)


def worker(project, kind, source, layout='standard'):
    key = os.environ.get('XDOCKER_JOB_ID','')
    group = Path('/proc/self/cgroup').read_text().strip().split('::')[-1]
    require(re.fullmatch('[a-f0-9]{32}',key) and group.endswith('/xdockerwork.slice/xdjob-'+key+'.scope'),
            '未获得调度名额')
    state,root = locations()
    print(PROTOCOL+' ready',flush=True)
    meta = metadata(sys.stdin.buffer,project,kind,source)
    require(shutil.disk_usage(root).free > meta['size'] + 1024**3,'快照空间不足')
    job = workspace(root, layout)
    private(job)
    identity = job.stat()
    receipt = {k:meta[k] for k in ('revision','branch','sha256','files','size','project','kind','source','scope')}
    receipt.update(layout=layout,task=meta.get('task',''),job_id=key,workspace=str(job),tool_id=job.name,uid=os.getuid(),
                   hostname=socket.gethostname(),created=int(time.time()))
    print('XDocker task',json.dumps(receipt,ensure_ascii=False),file=sys.stderr,flush=True)
    child = None
    cancelled = 0

    def cancel(sig,frame):
        nonlocal cancelled
        cancelled = sig
        if child is not None:
            child.send_signal(sig)
        else:
            raise InterruptedError('接收快照中断')

    code = 125
    keep = False
    rid = None
    with (job/'.home-task.json').open('x+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        json.dump(receipt,lock,ensure_ascii=False)
        lock.flush()
        try:
            rid = leases.register(state, root, 'job', job)
            for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
                signal.signal(sig,cancel)
            src,tmp,out = job/'src',job/'tmp',job/'output'
            for folder in (src,tmp,out):
                folder.mkdir(mode=0o700)
            unpack(sys.stdin.buffer,meta,src)
            cache = root/'go-cache'
            cache.mkdir(mode=0o700,exist_ok=True)
            private(cache)
            leases.register(state, root, 'cache', cache)
            env = dict(os.environ,TMPDIR=str(tmp),GOCACHE=str(cache),
                       PATH=str(Path.home()/'.local/bin')+':'+str(Path.home()/'.local/share/pnpm')+':'+os.environ['PATH'])
            for prefix in ('XDOCKER_BUILD_', 'HOME_BUILD_'):
                env.update({prefix+'OUT':str(out), prefix+'REV':meta['revision'], prefix+'SHA256':meta['sha256']})
            child = sp.Popen(meta['command'],cwd=src/meta['scope'],env=env,stdin=sp.DEVNULL)
            code = child.wait()
            if cancelled:
                code = 128+cancelled
        finally:
            for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
                signal.signal(sig,signal.SIG_IGN)
            try:
                private(job)
                require(os.path.samestat(identity,job.stat()) and
                        os.path.samestat(os.fstat(lock.fileno()),(job/'.home-task.json').lstat()),'目录身份变化')
                keep = code!=0 or not rid or referenced(job,CGROOT/group.lstrip('/'))
                observe_outputs(state,job,receipt)
                if not keep:
                    if code==0:
                        dest = export(job,receipt)
                        if dest:
                            artifact = leases.register(state, root, 'artifact', dest)
                            observe_outputs(state,dest,receipt,'artifact')
                            print('XDocker artifact resource:',artifact,file=sys.stderr,flush=True)
                    with leases.retiring(state, root, rid, job):
                        shutil.rmtree(job)
                    observe_outputs(state,job,receipt,'retired')
            except (OSError,ValueError,DockerError,sp.SubprocessError,sqlite3.Error,RuntimeError) as exc:
                print('回收或导出检查失败',type(exc).__name__,file=sys.stderr)
                keep = True
            if keep:
                print('任务失败，保留现场等待复核' if code else '保留任务现场，请核对引用',job,file=sys.stderr)
    if code==0 and keep:
        return 125
    return code if code>=0 else 128-code


def main(argv):
    os.umask(0o077)
    require(sys.platform=='linux' and os.getuid()!=0 and sys.version_info>=(3,11),
            '节点需要 Linux 普通用户和 Python 3.11 或更新版本')
    protocol,hostname,verb,*params = argv
    require(protocol==PROTOCOL and hostname==socket.gethostname(),'构建节点主机名或协议版本不符')
    if verb=='worker':
        return worker(*params)
    if verb in ('doctor','jobs'):
        return status([verb,*params])
    require(verb in ('run','run-short'), '未知构建请求，请核对节点版本')
    require(not os.getenv('XDOCKER_JOB_ID'),'禁止重复申请资源')
    layout = 'short' if verb=='run-short' else 'standard'
    project,kind,source,wait = params
    require(kind in KINDS and int(wait)>=0,'调度不可用或参数错误')
    state,_ = locations()
    os.execv(sys.executable,[sys.executable,'-IB',str(RUNNER),'--snapshot','--state',str(state),'--project',project,'--kind',kind,
             '--source',source,'--wait',wait,'--',sys.executable,'-IB',str(Path(__file__).resolve()),
             PROTOCOL,hostname,'worker',project,kind,source,layout])


if __name__=='__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError,KeyError,TypeError,EOFError,OSError,sqlite3.Error,sp.SubprocessError) as exc:
        print('xdocker-build node:',exc,file=sys.stderr)
        sys.exit(125)
