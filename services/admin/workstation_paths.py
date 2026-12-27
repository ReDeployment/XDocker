"""Instance-local path policy. A working root is never a scan or removal grant."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import time

from host_metrics import atomic_json, private_directory, read_json

DEFAULT = Path('/data')
NAME = 'environment.json'
KEYS = ('workspace', 'worktrees', 'runtime', 'build', 'backups', 'migrations')
AREAS = ('build', 'workspace', 'worktrees', 'runtime', 'migrations')
PROTECTED = {'etc', 'proc', 'sys', 'dev', 'boot', 'root', 'usr', 'bin', 'sbin', 'run', 'var', 'lib', 'lib64'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def absolute(value):
    require(isinstance(value, str) and 1 < len(value) <= 1024, '请填写绝对目录')
    path = Path(value)
    require(path.anchor == '/' and str(path) == value and path.parts[1] not in PROTECTED
            and path != Path('/home') and all(re.fullmatch(r'[\w][\w.+-]*', part)
                                             for part in path.parts[1:]), '请使用规范的非系统目录，不能包含隐藏目录或上级路径')
    require(path.resolve() == path, '路径不能经过软链接')
    return path


@dataclass(frozen=True)
class Layout:
    root: Path
    workspace: Path
    worktrees: Path
    runtime: Path
    build: Path
    backups: Path
    migrations: Path
    revision: int = 0

    def paths(self):
        return {key: str(getattr(self, key)) for key in KEYS}

    def scope(self, path):
        return next((k for k in AREAS if path.is_relative_to(getattr(self, k))), None)

    def relative(self, path):
        """Translate an authorized path to the logical names used in probe requests."""
        key = self.scope(path)
        if not key or '..' in path.parts:
            raise ValueError('超出工作环境')
        prefix = Path('runtime', 'home-build-'+str(os.getuid())) if key == 'build' else Path(key)
        return prefix/path.relative_to(getattr(self, key))

    def scopes(self):
        return tuple(str(getattr(self, k))+'/' for k in AREAS)


def layout(data=DEFAULT, paths=None, revision=0):
    if isinstance(data, Layout):
        return data
    root = Path(data)
    values = {}
    paths = {} if paths is None else paths
    require(isinstance(paths, dict) and set(paths) <= set(KEYS), '未知的工作目录')
    for k in KEYS:
        if k in paths:
            text = paths[k]
            require(isinstance(text, str) and text and '..' not in Path(text).parts
                    and str(Path(text)) == text and text != '.', '目录格式无效')
            values[k] = root/text.replace('{uid}', str(os.getuid()))
        elif k == 'build':
            values[k] = values['runtime']/('home-build-'+str(os.getuid()))
        elif k == 'migrations':
            values[k] = values['backups']/'migrations'
        else:
            values[k] = root/k
    return Layout(root, **values, revision=revision)


def recommended():
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if (home/'workspace').is_dir() and not (DEFAULT/'workspace').is_dir():
        return home
    if (DEFAULT/'workspace').is_dir() or os.path.ismount(DEFAULT):
        return DEFAULT
    return home if os.getuid() else DEFAULT


def resolve(spec, revision=0):
    require(isinstance(spec, dict) and set(spec) <= {'root', 'paths'}, '配置字段无效')
    env = layout(absolute(spec.get('root')), spec.get('paths', {}), revision)
    for key, value in env.paths().items():
        path = absolute(value)
        require(path != env.root and not env.root.is_relative_to(path), '子目录不能包含工作站根目录')
        for other in KEYS:
            if other == key or (key,other) in (('build','runtime'),('migrations','backups')):
                continue
            require(not path.is_relative_to(getattr(env, other)), '不同用途的目录不能重叠')
    return env


def legacy(station):
    # A mounted /data may be temporarily missing. Never silently relocate an enabled node.
    root = DEFAULT if (station/'enabled').is_file() else recommended()
    config = Path.home()/'.config/xdocker/build-node.json'
    if (station/'enabled').is_file() and config.is_file():
        setting = read_json(config)
        require(isinstance(setting,dict),'本机构建节点配置无效')
        if setting.get('state') == str(station) and isinstance(setting.get('runtime'),str):
            return dict(root=str(root), paths={'build': setting['runtime']})
    return dict(root=str(root), paths={})


def record(station):
    try:
        value = read_json(station/NAME)
    except FileNotFoundError:
        return dict(version=1, revision=0, spec=legacy(station), history=[])
    require(isinstance(value, dict) and value.get('version') == 1 and type(value.get('revision')) is int
            and value['revision'] > 0 and isinstance(value.get('history'), list)
            and 'spec' in value, '工作环境配置无效，请恢复上一版')
    return value


def load(station):
    saved = record(station)
    return resolve(saved['spec'], saved['revision'])


@contextmanager
def lock(station, exclusive=True):
    if exclusive:
        private_directory(station)
    else:
        require(station.resolve()==station.absolute() and station.stat().st_uid==os.getuid()
                and not station.stat().st_mode & 0o022, '工作站状态目录权限无效')
    fd = os.open(station/'environment.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


def initialize(station, spec=None, allowed=(), approved=None):
    """Only the local installer can authorize additional storage locations."""
    with lock(station):
        old = record(station)
        if old['revision']:
            require(spec is None or spec == old['spec'], '已有工作环境，请通过变更预览调整')
        else:
            if spec is not None and (station/'enabled').exists():
                require(resolve(spec)==resolve(old['spec']), '已启用的节点须先导入原配置，再在界面预览变更')
            old.update(spec=spec or old['spec'], revision=1)
        env = resolve(old['spec'], old['revision'])
        roots = sorted(set(old.get('allowed', [])) | {str(absolute(p)) for p in allowed} | {str(env.root)})
        old['allowed'] = roots
        grants = old.setdefault('approved', {})
        for key, path in list(env.paths().items()) + list((approved or {}).items()):
            require(key in KEYS, '未定义的目录用途')
            grants[key] = sorted(set(grants.get(key, [])) | {str(absolute(path))})
        atomic_json(station/NAME, old)
        return env


def prepare(env):
    """Local operator only. Create missing components without following links or changing permissions."""
    require(env.root.is_dir(), '请先挂载或准备工作站根目录')
    for key in KEYS:
        folder = getattr(env,key)
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
        fd = os.open('/',flags)
        try:
            for name in folder.parts[1:]:
                try:
                    child = os.open(name,flags,dir_fd=fd)
                except FileNotFoundError:
                    os.mkdir(name,mode=0o700,dir_fd=fd)
                    child = os.open(name,flags,dir_fd=fd)
                os.close(fd)
                fd = child
            info = os.fstat(fd)
            require(key!='build' or info.st_uid==os.getuid() and not info.st_mode&0o077,
                    '已有构建目录须由执行用户独占，未修改其权限')
        finally:
            os.close(fd)


def mounts(env):
    result = {}
    for k in KEYS:
        path = getattr(env, k)
        existing = next((p for p in (path, *path.parents) if p.is_dir()), None)
        if existing is None:
            continue
        dev = existing.stat().st_dev
        entry = result.setdefault(dev, dict(device=f'{os.major(dev)}:{os.minor(dev)}',
                                          free=shutil.disk_usage(existing).free, areas=[]))
        entry['areas'].append(k)
    return list(result.values())


def blockers(station):
    reasons = []
    if (station.parent/'updates/maintenance').exists():
        reasons.append('管理端更新中')
    for file, query, msg in (
        ('usage.sqlite3', "SELECT count(*) FROM jobs WHERE status IN ('waiting','running')", '排队或运行中的任务'),
        ('resources.sqlite3', 'SELECT count(*) FROM leases WHERE released IS NULL', '未归还的资源引用')):
        path = station/file
        if path.exists():
            from contextlib import closing
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                n = db.execute(query).fetchone()[0]
                if n:
                    reasons.append(f'{msg} {n} 项')
    if (station/'temporary-state.json').is_file():
        scan = read_json(station/'temporary-state.json')
        if scan.get('started') or scan.get('requested'):
            reasons.append('目录盘点尚未结束')
    for path in (station.parent/'source-protection/runner.lock',):
        if path.exists():
            with path.open('rb') as fp:
                try:
                    fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    reasons.append('源码保护正在执行')
    return reasons


def storage(env, proc=Path('/proc')):
    """Report current mount visibility, without writing probes or guessing reboot behavior."""
    def read(path):
        try:
            return (proc/path).read_text(errors='replace')
        except OSError:
            return ''

    kernel = read('sys/kernel/osrelease').lower()
    platform = ('WSL2' if 'wsl2' in kernel else 'WSL' if 'microsoft' in kernel
                else 'Linux' if kernel else '未知环境')
    points = {}
    for line in read('self/mountinfo').splitlines():
        left, sep, right = line.partition(' - ')
        fields = left.split()
        if not sep or len(fields)<6 or len(right.split())<3:
            continue
        mount = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1],8)), fields[4]))
        fs, _, options = right.split()[:3]
        points[mount] = dict(mount=str(mount), filesystem=fs,
                             readOnly='ro' in (fields[5]+','+options).split(','))

    areas = {}
    for key in ('root', *KEYS):
        path = getattr(env, key)
        info = next((points[p] for p in (path, *path.parents) if p in points), {})
        try:
            path.stat()
        except FileNotFoundError:
            status = '未创建或未挂载'
        except OSError:
            status = '无法访问'
        else:
            if not path.is_dir():
                status = '路径被文件占用'
            elif not info:
                status = '挂载信息不可用'
            elif info['readOnly']:
                status = '只读挂载'
            else:
                status = '可读写' if os.access(path, os.R_OK | os.W_OK | os.X_OK) else '权限不足'
        areas[key] = dict(info, status=status)
    return dict(platform=platform, areas=areas)


def describe(station):
    saved = record(station)
    env = resolve(saved['spec'],saved['revision'])
    return dict(spec=saved['spec'], revision=env.revision, paths=env.paths(), mounts=mounts(env), storage=storage(env),
                history=saved['history'], allowed=saved.get('allowed',[str(env.root)]),
                exists={k:getattr(env,k).is_dir() for k in KEYS})


def preview(station, saved, spec):
    env = resolve(spec)
    old = resolve(saved['spec'])
    allowed = saved.get('allowed', [str(old.root)])
    require(str(env.root) in allowed, '此根目录尚未由主机管理员授权')
    require(env.root.is_dir() and os.access(env.root, os.R_OK|os.X_OK), '根目录不可用，请核对挂载及权限')
    changes = []
    blocked = blockers(station)
    for key in KEYS:
        src, dst = getattr(old,key), getattr(env,key)
        if src == dst:
            continue
        # Never allow web input to turn an arbitrary sibling of workspace into a scan root.
        require(any(dst == getattr(layout(base),key) for base in allowed)
                or str(dst) in saved.get('approved',{}).get(key,[]), '此用途的目标路径尚未由主机管理员授权')
        if not dst.is_dir() or not os.access(dst,os.R_OK|os.X_OK):
            blocked.append(f'请先准备可访问的目录 {dst}')
        elif key == 'build' and (dst.stat().st_uid != os.getuid() or dst.stat().st_mode & 0o077
                                 or not os.access(dst,os.W_OK)):
            blocked.append('构建目录须由执行用户独占且可写')
        changes.append(dict(key=key, before=str(src), after=str(dst)))
    if changes:
        if (station/'resources.sqlite3').exists():
            from contextlib import closing
            with closing(sqlite3.connect((station/'resources.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_cases'").fetchone() and db.execute(
                        "SELECT 1 FROM review_cases WHERE queued<>'' OR status IN ('queued','working','isolated','uncertain') LIMIT 1").fetchone():
                    blocked.append('请先完成回收队列并处理隔离项')
    require(changes or spec != saved['spec'] or not saved['revision'], '没有需要保存的修改')
    identities = [(getattr(env,k).stat().st_dev,getattr(env,k).stat().st_ino) if getattr(env,k).is_dir()
                  else None for k in KEYS]
    basis = json.dumps([saved['revision'], spec, changes, blocked, identities], sort_keys=True).encode()
    return dict(changes=changes, blocked=blocked, proof=hashlib.sha256(basis).hexdigest(),
                message='保留已有项目、备份授权、版本和制品。重新盘点前暂停回收。')


def register_environment(app, state, audit):
    from flask import jsonify, request
    station = Path(state)/'workstation'

    @app.route('/api/resources/environment',methods=['GET','POST'])
    def environment():
        if not app.config.get('NATIVE_MODE'):
            return jsonify(enabled=False, writable=False) if request.method=='GET' else (jsonify(error='需要原生节点'),403)
        writable = app.config.get('NATIVE_OPERATIONS_ENABLED',False)
        try:
            if request.method == 'GET':
                return jsonify(enabled=True, writable=writable, **describe(station))
            if not writable:
                return jsonify(error='当前实例仅允许查看'),403
            body = request.get_json()
            require(isinstance(body,dict) and body.get('action') in ('preview','apply'), '未知操作')
            with lock(station):
                saved = record(station)
                if body.get('revision') != saved['revision']:
                    return jsonify(error='配置已变化，请刷新后重新预览'),409
                spec = body.get('spec')
                result = preview(station, saved, spec)
                if body['action']=='preview':
                    return jsonify(**result)
                if result['blocked'] or body.get('proof') != result['proof']:
                    return jsonify(error='目录仍被占用或预览已过期，请重新检查'),409
                previous = dict(revision=saved['revision'], at=int(time.time()), spec=saved['spec'])
                saved.update(spec=spec,revision=saved['revision']+1,history=[previous,*saved['history'][:19]])
                from temporary_resources import control
                with control(station) as info:
                    if info.get('started') or info.get('requested'):
                        return jsonify(error='目录盘点尚未结束'),409
                    atomic_json(station/NAME,saved)
                    if (station/'enabled').exists():
                        info.update(requested=int(time.time()),inspection=True)
            audit('environment.apply','workstation',str(saved['revision']))
            return jsonify(enabled=True, writable=writable, **describe(station))
        except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
            message = str(exc) if type(exc) is ValueError else '无法核对工作目录，请检查配置和权限'
            return jsonify(error=message),400
