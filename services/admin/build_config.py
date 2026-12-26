"""Node-local controls shared by the native console and xdocker-build."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import stat
import time
import uuid

from workstation import KINDS, block, database, enabled, latest, policy

NODE_CONFIG = Path.home()/'.config/xdocker/build-node.json'
# The existing settings table reserves 1 for workstation resource limits.
BUILD_SETTINGS = 2
# Keep the v1 rule format readable by earlier consoles. Both rows share one transaction.
DIRECT_PROJECTS = 3
DEFAULT_RULE = dict(enabled=True, kinds=list(KINDS), wait=None)


def private(path):
    info = path.lstat()
    if not (path.is_absolute() and path.resolve() == path and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid() and not info.st_mode & 0o077):
        raise ValueError('需要当前用户的私有目录 '+str(path))


def locations(path):
    info = path.lstat()
    if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077):
        raise ValueError('节点配置须为当前用户的私有文件')
    settings = json.loads(path.read_text())
    if not isinstance(settings, dict) or not isinstance(settings.get('state'),str):
        raise ValueError('节点配置无效')
    state = Path(settings['state'])
    private(state)
    from workstation_paths import NAME, load
    if (state/NAME).exists():
        root = load(state).build
    elif isinstance(settings.get('runtime'),str):
        root = Path(settings['runtime'].replace('{uid}',str(os.getuid())))
    else:
        raise ValueError('请先初始化工作环境或提供旧节点构建路径')
    private(root)
    if not (enabled(state) and (state/'usage.sqlite3').is_file()):
        raise ValueError('工作站调度未启用')
    return state, root


def project_name(name):
    if not isinstance(name, str) or not re.fullmatch(r'[\w][\w.+@-]{0,79}', name):
        raise ValueError('项目名无效')


def validate_rule(rule):
    if not isinstance(rule, dict) or rule.keys() != DEFAULT_RULE.keys() or type(rule['enabled']) is not bool:
        raise ValueError('请检查接收开关和配置项')
    kinds, wait = rule['kinds'], rule['wait']
    if (not isinstance(kinds, list) or not kinds or any(k not in KINDS for k in kinds)
            or len(set(kinds)) != len(kinds)):
        raise ValueError('至少选择一种有效任务类型')
    if wait is not None and (type(wait) is not int or not 0 <= wait <= 86400):
        raise ValueError('排队上限应留空或填写 0 到 86400 秒的整数')


def direct_projects(db):
    row = db.execute('SELECT value FROM settings WHERE id=?', (DIRECT_PROJECTS,)).fetchone()
    names = json.loads(row[0]) if row else []
    if not isinstance(names, list):
        raise ValueError('本机调度配置异常')
    for name in names:
        project_name(name)
    return names


def read_config(db):
    row = db.execute('SELECT value FROM settings WHERE id=?', (BUILD_SETTINGS,)).fetchone()
    if row is None:
        if direct_projects(db):
            raise ValueError('本机调度配置缺少关联策略')
        return dict(revision='initial', node=DEFAULT_RULE.copy(), projects={}, direct=[])
    data = json.loads(row[0])
    if (not isinstance(data, dict) or set(data) != {'node','projects','revision'}
            or not isinstance(data['projects'], dict) or not isinstance(data['revision'], str)):
        raise ValueError('构建配置异常')
    validate_rule(data['node'])
    for name, rule in data['projects'].items():
        project_name(name)
        validate_rule(rule)
    data['direct'] = direct_projects(db)
    if set(data['direct']) - data['projects'].keys():
        raise ValueError('本机调度配置缺少关联策略')
    return data


def authorize(state, project, kind, wait, *, direct=False):
    with database(state) as db:
        # Unenrolled tools keep their original limits and legacy project names.
        if direct and project not in direct_projects(db):
            return wait
        project_name(project)
        data = read_config(db)
    limits = [('构建节点', data['node'])]
    if (Path(state).parent/'registry.sqlite3').exists():
        from project_groups import group_policy
        group = group_policy(state, project)
        if group and group['rule'] is not None:
            validate_rule(group['rule'])
            limits.append(('项目组 '+group['name'], group['rule']))
    limits.append(('项目 '+project, data['projects'].get(project, DEFAULT_RULE)))
    for label, rule in limits:
        if not rule['enabled']:
            raise ValueError(label+' 已暂停接收新任务')
        if kind not in rule['kinds']:
            raise ValueError(label+' 未开放任务类型 '+kind)
        if rule['wait'] is not None:
            wait = min(wait, rule['wait'])
    return wait


def change(data, body):
    if not isinstance(body, dict) or body.get('action') not in ('node', 'project', 'reset'):
        raise ValueError('未知的构建配置操作')
    action = body['action']
    keys = {'action', 'previous'}
    if action != 'node':
        keys.add('project')
        project_name(body.get('project'))
    if action == 'project' and 'direct' in body:
        keys.add('direct')
        if type(body['direct']) is not bool:
            raise ValueError('本机调度开关无效')
    if action != 'reset':
        keys.add('rule')
        validate_rule(body.get('rule'))
    if body.keys() != keys:
        raise ValueError('配置包含不支持的字段')
    if body['previous'] != data['revision']:
        return False
    if action == 'node':
        data['node'] = body['rule']
    elif action == 'project':
        data['projects'][body['project']] = body['rule']
    else:
        if body['project'] not in data['projects']:
            raise ValueError('该项目已跟随节点')
        del data['projects'][body['project']]
    if action == 'reset' or 'direct' in body:
        direct = set(data['direct'])
        if body.get('direct'):
            direct.add(body['project'])
        else:
            direct.discard(body['project'])
        data['direct'] = sorted(direct)
    data['revision'] = uuid.uuid4().hex
    return True


def register_build_config(app, state, audit):
    from flask import jsonify, request
    root = Path(state)/'workstation'

    @app.route('/api/resources/build-config', methods=['GET', 'POST'])
    def build_config():
        write = request.method == 'POST'
        writable = bool(app.config.get('NATIVE_OPERATIONS_ENABLED'))
        if not app.config.get('NATIVE_MODE') or not enabled(root):
            if write:
                return jsonify(error='构建节点未启用'), 403
            return jsonify(enabled=False)
        if write and not writable:
            return jsonify(error='当前实例仅允许查看构建配置'), 403
        checkout = Path(app.config['HOST_ROOT'])
        try:
            actual, runtime = locations(NODE_CONFIG)
            if actual != root.resolve() or not checkout.is_absolute() or not (checkout/'scripts/xdocker_build_node.py').is_file():
                raise ValueError
        except (KeyError, TypeError, ValueError, OSError):
            return jsonify(error='请检查服务用户的 build-node.json、工作站目录与节点脚本'), 503
        now = int(time.time())
        try:
            with database(root, write=write) as db:
                data = read_config(db)
                if write:
                    body = request.get_json()
                    try:
                        if not change(data, body):
                            return jsonify(error='配置已变更，请关闭弹窗并刷新后重新核对'), 409
                    except ValueError as exc:
                        return jsonify(error=str(exc)), 400
                    rules = {k:data[k] for k in ('node','projects','revision')}
                    db.executemany('INSERT OR REPLACE INTO settings VALUES(?,?)',
                                   [(BUILD_SETTINGS, json.dumps(rules)),
                                    (DIRECT_PROJECTS, json.dumps(data['direct']))])
                else:
                    p, sample = policy(db), latest(db)
                    blocked = {k:block(k, sample, p, now) for k in KINDS}
                    projects = [dict(r) for r in db.execute("""
                        SELECT project, max(created) AS last, count(*) AS jobs,
                            group_concat(DISTINCT source) AS sources,
                            sum(status='running') AS running, sum(status='waiting') AS waiting
                        FROM jobs GROUP BY project ORDER BY last DESC""")]
                    for item in projects:
                        item['sources'] = sorted(filter(None, (item['sources'] or '').split(',')))
        except (ValueError, RuntimeError, sqlite3.Error, TypeError, KeyError):
            return jsonify(error='工作站配置或记录无法读取，请检查后重试'), 503
        if write:
            audit('build-config.'+body['action'], body.get('project', socket.gethostname()),
                  json.dumps(dict(revision=data['revision'], rule=body.get('rule'),
                                  direct=body.get('project') in data['direct'])))
            return jsonify(ok=True, config=data)
        from project_identity import identities
        index = identities(app)
        return jsonify(enabled=True, writable=writable, config=data, projects=projects, at=now,
                       identity=dict(names=index['names'], links=index['links']), org=index.get('org'),
                       hostname=socket.gethostname(), checkout=str(checkout), runtime=str(runtime),
                       available=shutil.disk_usage(runtime).free, sample_at=sample.get('at'),
                       blocked=blocked, kinds=list(KINDS))
