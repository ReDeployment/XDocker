"""An authenticated intent queue. Admin never executes the installer or receives a release URL."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import time
from flask import jsonify, request
from host_metrics import read_json, atomic_json, private_directory

DEFAULT = dict(channel='stable', mode='notify', pin='', start=2, end=4, revision=0)
ACTIONS = ('check', 'download', 'install', 'rollback')
SHA = r'[0-9a-f]{40}'


def running():
    return os.environ.get('XDOCKER_REVISION') or os.environ.get('ADMIN_DEPLOY_REVISION', 'development')


def read(path, default=None):
    try:
        return read_json(path, 256*1024)
    except FileNotFoundError:
        return default


@contextmanager
def guard(folder, name='queue', blocking=True):
    private_directory(folder)
    fd = os.open(folder/(name+'.lock'), os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        yield


def policy(values):
    if (not isinstance(values,dict) or values.keys()!=DEFAULT.keys()
            or values['channel'] not in ('stable','beta','development','pinned')
            or values['mode'] not in ('manual','notify','download','auto')
            or any(type(values[k]) is not int or not 0 <= values[k] <= 23 for k in ('start','end'))
            or type(values['revision']) is not int or values['start']==values['end']
            or not isinstance(values['pin'],str)
            or (not re.fullmatch(SHA,values['pin']) if values['channel']=='pinned' else values['pin']!='')):
        raise ValueError('请核对渠道、完整提交号和维护时间')
    return values


def in_window(values, hour):
    a,b = values['start'],values['end']
    return a <= hour < b if a < b else hour >= a or hour < b


def update_source(folder, status):
    """Expose only the source category. Older workers use the service account's default profile."""
    if status.get('source') in ('local','github'):
        return status['source']
    if status.get('kind') != 'native':
        return 'unknown'
    profile = Path.home()/'.config/xdocker/update.json'
    try:
        if profile.lstat().st_uid != os.getuid():
            return 'unknown'
        cfg = read_json(profile, 16384)
        if (isinstance(cfg, dict) and cfg.get('kind') == 'native' and
                cfg.get('state') == str(folder.parent) and cfg.get('publicKey')):
            return 'local' if cfg.get('feed') else 'github'
    except (OSError, ValueError):
        pass
    return 'unknown'


def update_phase(status, action, maintenance, current, settings):
    if maintenance:
        if not status.get('busy'):
            return 'recovery'
        return 'verifying' if status.get('current') != current else 'switching'
    if action:
        return action if status.get('busy') else 'queued'
    if status.get('busy'):
        return 'processing'
    if status.get('error'):
        return 'failed'
    if status.get('held'):
        return 'paused'
    candidate = status.get('candidate')
    if isinstance(candidate, dict) and candidate.get('sha'):
        if status.get('ready') == candidate['sha']:
            return 'scheduled' if settings['mode']=='auto' and status.get('installable') else 'ready'
        return 'available'
    return 'idle'


def snapshot(folder, writable):
    status = read(folder/'status.json',{})
    settings = policy(read(folder/'policy.json',DEFAULT))
    current = running()
    online = (status.get('current') == current and bool(re.fullmatch(SHA,current))
              and 0 <= time.time()-status.get('heartbeat',0) < 300)
    pending = read(folder/'request.json',{})
    if status.get('revision') != settings['revision']:
        status = {k:v for k,v in status.items() if k not in ('candidate','ready','checked','error')}
    maintenance = (folder/'maintenance').exists()
    action = pending.get('action','')
    phase = update_phase(status, action, maintenance, current, settings)
    next_check = None
    if online and settings['mode'] != 'manual' and not status.get('held') and not maintenance:
        next_check = (status['checked'] + 6*3600) if status.get('checked') else 0
    return dict(current=current, policy=settings, online=online, status=status,
                source=update_source(folder,status), nextCheck=next_check, phase=phase,
                pending=action, writable=bool(writable and online and not maintenance))


def register_updates(app, state, audit):
    folder = Path(state)/'updates'

    @app.route('/api/resources/system-updates', methods=['GET','POST'])
    def updates():
        writable = app.config.get('NATIVE_OPERATIONS_ENABLED') if app.config.get('NATIVE_MODE') else True
        try:
            if request.method == 'GET':
                return jsonify(snapshot(folder,writable))
            body = request.get_json()
            if not isinstance(body,dict):
                return jsonify(error='请求无效'),400
            with guard(folder):
                info = snapshot(folder,writable)
                action = body.get('action')
                if not info['writable']:
                    return jsonify(error='当前实例只读或主机更新器尚未就绪'),403
                if (info['pending'] or info['status'].get('busy') or (folder/'maintenance').exists()
                        or body.get('revision') != info['policy']['revision'] or body.get('current') != info['current']):
                    return jsonify(error='版本已变化或有任务在执行，请刷新'),409
                if action == 'policy' and set(body)=={'action','revision','current','values'}:
                    values = policy(body['values'])
                    if values['mode']=='auto' and not info['status'].get('installable'):
                        return jsonify(error='此主机尚未允许自动安装'),409
                    atomic_json(folder/'policy.json',dict(values,revision=info['policy']['revision']+1))
                elif action in ACTIONS and set(body)=={'action','revision','current','target'}:
                    status = info['status']
                    target = (status.get('previous') if action=='rollback' else
                              (status.get('candidate') or {}).get('sha')) if action!='check' else info['current']
                    if (action in ('install','rollback') and not status.get('installable') or
                            not target or target!=body['target'] or
                            action=='install' and status.get('ready')!=target):
                        return jsonify(error='请先检查并下载指定版本'),409
                    atomic_json(folder/'request.json',dict(body,at=int(time.time())))
                else:
                    return jsonify(error='不支持此操作'),400
                audit('updates.'+action,'XDocker',body.get('target',info['current']))
                return jsonify(snapshot(folder,writable)),202
        except (OSError,ValueError,TypeError,KeyError):
            return jsonify(error='请核对更新策略、私有目录权限及更新器状态'),400
