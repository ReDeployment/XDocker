"""Directory inspection policy. Reporting never changes discovery or grants cleanup rights."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time

from workstation_paths import layout, load
from host_metrics import read_json, atomic_json

VERSION = 1
SCOPES = ('workspace', 'worktrees', 'build', 'runtime', 'migrations')
CHECKS = ('caches', 'outputs', 'unknown')
POLICY = 'directory-rules.json'
INDEX = 'directory-reports.json'
LIMIT = 30
# No wildcard exemptions. Only specified location checks may have a documented alternative.
EXEMPTIBLE = {'tree', 'copy', 'output', 'layout', 'cache', 'archive'}
KEY = re.compile(r'[a-f0-9]{32}')


def standard_task_tree(path, common, data=Path('/data')):
    """Only a single task directly under the matching repository qualifies."""
    repo = Path(common)
    tree = Path(path)
    return (repo.name == '.git' and bool(repo.parent.name) and '..' not in tree.parts
            and tree.parent == layout(data).worktrees/repo.parent.name)


def require(condition, message='请检查目录规范的参数'):
    if not condition:
        raise ValueError(message)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:32]


def policy(state):
    try:
        value = read_json(state/POLICY, 512*1024)
    except FileNotFoundError:
        return dict(revision=0, scopes=list(SCOPES), checks=list(CHECKS), exceptions=[])
    require(isinstance(value, dict) and set(value) == {'revision', 'scopes', 'checks', 'exceptions'}
            and type(value['revision']) is int and isinstance(value['exceptions'], list)
            and len(value['exceptions']) <= 100)
    choices(value['scopes'], SCOPES, required=True)
    choices(value['checks'], CHECKS)
    for entry in value['exceptions']:
        require(isinstance(entry, dict) and set(entry) == {'key', 'path', 'rule', 'project', 'owner', 'reason', 'until'}
                and isinstance(entry['key'], str) and KEY.fullmatch(entry['key'])
                and entry['rule'] in EXEMPTIBLE and type(entry['until']) is int
                and all(isinstance(entry[k], str) for k in ('path', 'project', 'owner', 'reason')))
    return value


def choices(values, allowed, required=False):
    require(isinstance(values, list) and (not required or values)
            and all(k in allowed for k in values) and len(set(values)) == len(values),
            '请至少选择一个允许的目录范围，并检查重复项')
    return [k for k in allowed if k in values]


def index(state):
    try:
        result = read_json(state/INDEX, 256*1024)
    except FileNotFoundError:
        return []
    require(isinstance(result, list) and len(result) <= LIMIT
            and all(isinstance(i, dict) and type(i.get('slot')) is int and 0 <= i['slot'] <= LIMIT
                    and KEY.fullmatch(i['revision']) for i in result), '报告索引不可读')
    return result


def snapshot(state, records, revision=None):
    if not records and revision is None:
        return None
    ref = records[0] if revision is None else next((v for v in records if v['revision'] == revision), None)
    require(ref is not None, '该报告已轮换，请刷新记录')
    data = read_json(state/('directory-report-%02d.json' % ref['slot']))
    require(data['revision'] == ref['revision'], '报告版本已变化，请刷新记录')
    return data


def save_snapshot(state, report, history):
    # One spare slot keeps the last successful index intact even on a full disk.
    used = {r['slot'] for r in history}
    slot = next(n for n in range(LIMIT+1) if n not in used)
    atomic_json(state/('directory-report-%02d.json' % slot), report)
    header = {k:report[k] for k in ('at','revision','version','policy','basis','totals','changes','partial')}
    updated = [dict(header, slot=slot)] + [r for r in history if r['revision'] != report['revision']]
    atomic_json(state/INDEX, updated[:LIMIT])


def view(state, inventory):
    """Read cached data only, never stat directories when a browser refreshes."""
    saved = policy(state)
    records = index(state)
    report = snapshot(state, records)
    now = int(time.time())
    env = load(state)
    current = bool(inventory.get('environmentRevision',0) == env.revision and report and report['revision'] == inventory.get('revision')
                   and report['version'] == VERSION and report['policy'] == saved['revision']
                   and 0 <= now-report['at'] <= 6*3600+900
                   and not any(report['at'] < e['until'] <= now for e in saved['exceptions']))
    failed = bool(inventory.get('directoryExpected') and
                  (not report or report['revision'] != inventory.get('revision')))
    return dict(report=report, current=current, failed=failed, settings=saved, history=records,
                root=str(env.root), paths=env.paths(), build=env.build.name, version=VERSION)


def change(state, body, now=None):
    """Called under the existing inventory control lock, with native operations and CSRF verified."""
    now = int(time.time()) if now is None else now
    saved = policy(state)
    require(type(body['previous']) is int and body['previous'] == saved['revision'],
            '目录规范已由其他人更新，请刷新后核对')
    op = body['action']
    require(op in ('directory-policy', 'directory-except', 'directory-revoke'))
    if op == 'directory-policy':
        scopes = choices(body['scopes'], SCOPES, required=True)
        checks = choices(body['checks'], CHECKS)
        require((scopes, checks) != (saved['scopes'], saved['checks']), '配置没有变化')
        saved.update(scopes=scopes, checks=checks)
    else:
        key = body['key']
        require(isinstance(key, str) and KEY.fullmatch(key))
        remaining = [e for e in saved['exceptions'] if e['key'] != key]
        if op == 'directory-revoke':
            require(len(remaining) < len(saved['exceptions']), '例外已不存在')
        else:
            report = snapshot(state, index(state))
            require(report and report['revision'] == body['revision'] == read_json(state/'temporary.json')['revision']
                    and report['version'] == VERSION and report['policy'] == saved['revision']
                    and 0 <= now-report['at'] <= 6*3600+900, '报告已变化或过期，请重新体检')
            row = next((v for v in report['items'] if v['key'] == key), None)
            require(row and row['rule'] in EXEMPTIBLE and row.get('canExcept')
                    and row['status'] in ('verify','issue'), '该项不能登记位置例外')
            owner, reason, days, project = body['owner'], body['reason'], body['days'], body['project']
            require(isinstance(project, str) and project.isprintable() and 1 <= len(project.strip()) <= 100,
                    '请填写适用项目')
            require(isinstance(owner, str) and re.fullmatch(r'[\w.@+-]{1,64}', owner)
                    and isinstance(reason, str) and reason.isprintable() and 2 <= len(reason.strip()) <= 180
                    and type(days) is int and 1 <= days <= 365, '请填写负责人、例外理由和 1 至 365 天的期限')
            require(len(remaining) < 100, '请先撤销已到期或不用的例外')
            # Only use a server-supplied, reviewed item. A replaced directory cannot inherit an exception.
            from temporary_scan import directory, extra_mount, fingerprint, mountpoints
            require(not extra_mount(load(state), Path(row['path']), set(mountpoints())),
                    '原路径有额外挂载，请重新核实')
            with directory(Path(row['path'])) as fd:
                require(digest(fingerprint(os.fstat(fd))) == row['observation'], '原目录已变化，请重新体检')
            remaining.append(dict(key=key, path=row['path'], rule=row['rule'], owner=owner, project=project.strip(),
                                  reason=reason.strip(), until=now+days*86400))
        saved['exceptions'] = remaining
    saved['revision'] += 1
    atomic_json(state/POLICY, saved)
    return saved['revision']
