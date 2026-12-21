"""Node-local artifact handoffs. All filesystem operations on project data are read-only."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
import uuid

from build_config import private, project_name
from resource_leases import check, ensure_identity, reconcile_open, registry
from temporary_scan import directory

LABEL = r'[A-Za-z0-9][A-Za-z0-9.+_@-]{0,127}'
KEY = r'[a-f0-9]{32}'
SHA = r'[a-f0-9]{64}'
MAX = 1024**2


def valid(value, pattern=LABEL):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def unique(pairs):
    check(len(dict(pairs)) == len(pairs), '重复的 JSON 字段')
    return dict(pairs)


def decode(raw, limit=65536):
    check(0 < len(raw) <= limit, '记录过大或为空')
    record = json.loads(raw, object_pairs_hook=unique)
    check(isinstance(record, dict), '需要 JSON 对象')
    return record


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_file(path, *, restricted=True, limit=MAX):
    with directory(path.parent) as fd:
        file = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file, 'rb') as stream:
            st = os.fstat(file)
            check(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1
                  and st.st_size <= limit and (not restricted or not st.st_mode & 0o077), '文件类型、长度或权限异常')
            raw = stream.read(limit+1)
            check(len(raw) == st.st_size and st.st_ctime_ns == os.fstat(file).st_ctime_ns, '读取期间文件变化')
            return raw


def absent(path):
    # Missing parents, permission errors and dangling links are NOT evidence of removal.
    with directory(path.parent) as fd:
        try:
            os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return True
    return False


def grant(state, base, client, project, instance, component, root, rotate=False, adapter=''):
    """Trusted local administrator only. Refuse to reassign an existing scope or overwrite a key."""
    project_name(project)
    check(valid(instance) and valid(component), '实例或组件标识无效')
    private(client.parent)
    private(base)
    from powerx_evidence import allowed
    if adapter:
        check(allowed(adapter, root, project, instance, component), '项目运行目录与只读适配器不匹配')
    else:
        check(root.is_relative_to(base.parent) and not root.is_relative_to(base)
              and len(root.relative_to(base.parent).parts) >= 2 and root.name == 'releases'
              and not root.relative_to(base.parent).parts[0].startswith('home-build-'), '仅允许项目运行目录的 releases')
    private(root)
    st = root.stat()
    check(not client.is_relative_to(root) and not client.is_relative_to(base), '凭据不能放在制品或构建目录中')
    token = secrets.token_hex(32)
    cid = uuid.uuid4().hex
    identity = (project, instance, component)
    with registry(state, create=True) as db:
        scope = db.execute('SELECT * FROM artifact_clients WHERE project=? AND instance=? AND component=?',
                           identity).fetchone()
        if rotate:
            check(scope and adapter == scope['adapter'] and (scope['root'], scope['dev'], scope['ino']) == (str(root), st.st_dev, st.st_ino),
                  '轮换对象与原登记不一致')
            cid = scope['id']
            db.execute('UPDATE artifact_clients SET credential=? WHERE id=?', (digest(token.encode()), cid))
        else:
            check(not scope, '已有凭据，请显式轮换')
            for row in db.execute('SELECT root,dev,ino FROM artifact_clients'):
                other = Path(row['root'])
                check(not (other.is_relative_to(root) or root.is_relative_to(other)
                           or (row['dev'], row['ino']) == (st.st_dev, st.st_ino)), '运行目录已有归属')
            db.execute("""INSERT INTO artifact_clients(id,project,instance,component,root,dev,ino,credential,adapter)
                       VALUES(?,?,?,?,?,?,?,?,?)""", (cid, *identity, str(root), st.st_dev, st.st_ino,
                                                   digest(token.encode()), adapter))
        fd = os.open(client, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as out:
            out.write(encode(dict(id=cid, token=token))+'\n')
            out.flush()
            os.fsync(fd)
    return dict(version=1, client_id=cid, project=project, instance=instance, component=component, root=str(root))


def authenticate(db, client):
    private(client.parent)
    key = decode(read_file(client, limit=4096))
    check(valid(key.get('id'), KEY) and valid(key.get('token'), SHA), '项目凭据无效')
    row = db.execute('SELECT * FROM artifact_clients WHERE id=?', (key['id'],)).fetchone()
    check(row and hmac.compare_digest(row['credential'], digest(key['token'].encode())), '项目凭据无效或已轮换')
    return validate_root(row)


def validate_root(row):
    root = Path(row['root'])
    private(root)
    st = root.stat()
    check((st.st_dev, st.st_ino) == (row['dev'], row['ino']), '运行目录已更换')
    return row


def owned(db, client, rid):
    check(valid(rid, KEY), '资源编号无效')
    row = db.execute("""SELECT r.*, l.project,l.released,l.outcome,d.client,d.origin,d.version,d.transferred,
                         d.generation AS handed,d.derived_from,s.receipt,s.parent_dev,s.parent_ino
                         FROM resources r JOIN leases l ON l.resource=r.id AND l.job=r.owner
                         LEFT JOIN deliveries d ON d.resource=r.id LEFT JOIN artifact_sources s ON s.resource=r.id
                         WHERE r.id=? AND r.kind='artifact'""", (rid,)).fetchone()
    check(row and row['uid'] == os.getuid() and row['project'] == client['project']
          and row['client'] in (None, client['id']), '制品不存在或不属于当前项目及组件')
    return row


def check_source(db, client, base, data):
    row = owned(db, client, data['resource_id'])
    check(not row['removed'] and row['released'] and row['outcome'] in ('done', 'failed', 'interrupted'),
          '制品已回收或未确认构建结束')
    check(not db.execute('SELECT 1 FROM leases WHERE resource=? AND released IS NULL', (row['id'],)).fetchone(),
          '仍有任务引用制品')
    check(row['tool'] and row['revision'] and data['job_id'] == row['owner'] and data['tool_id'] == row['tool']
          and data['revision'] == row['revision'], '原始任务、工具或源码摘要不匹配')
    if row['derived_from']:
        check(row['version'] and client['adapter'] == 'framework', '派生制品登记不一致')
        return row
    origin = Path(row['origin'] or row['path'])
    private(base)
    st = base.stat()
    check(origin.parent == base and valid(origin.name, r'artifacts-[\w-]+')
          and st.st_dev == row['dev'] and (not row['receipt'] or
          (st.st_dev, st.st_ino) == (row['parent_dev'], row['parent_ino'])), '构建根与登记不符')
    check(absent(origin), '构建目录仍存在或路径已复用')
    return row


def verify_target(row, target, client):
    with directory(target) as fd:
        st = os.fstat(fd)
        ensure_identity(row, (st.st_dev, st.st_ino, st.st_uid))
        check(not st.st_mode & 0o077, '制品目录权限异常')
        raw = read_file(target/'.xdocker-receipt.json', restricted=False)
        data = decode(raw, MAX)
        check((not row['receipt'] or digest(raw) == row['receipt']) and data.get('uid') == row['uid']
              and data.get('project') == row['project'] and data.get('tool_id') == row['tool']
              and (data.get('scheduler_job_id') or data.get('job_id') or data.get('scheduler')) == row['owner']
              and (data.get('sha256') or data.get('revision') or data.get('commit')) == row['revision']
              and data.get('destination') == (row['origin'] or row['path']), '移交回执与来源不一致')
        component = data.get('component')
        if not component and data.get('scope') in ('backend','web-admin'):
            component = data['scope']
        check((not component or component == client['component'])
              and (not data.get('instance') or data['instance']==client['instance']), '回执的组件或实例不匹配')
        with directory(target) as again:
            check(os.path.samestat(st, os.fstat(again)), '核验期间制品已更换')
        return digest(raw)


def references(db, client):
    result = dict(current=None, previous=None, protected=[])
    for role, name in db.execute('SELECT role,version FROM release_refs WHERE client=? ORDER BY version', (client,)):
        if role == 'protected':
            result[role].append(name)
        else:
            result[role] = name
    return result


def set_references(db, client, data, now):
    cid = client['id']
    current, previous, pins = data['current'], data['previous'], data['protected']
    check(isinstance(pins, list) and len(pins) <= 256 and all(valid(p) for p in pins)
          and len(pins) == len(set(pins)) and (current is None or valid(current))
          and (previous is None or valid(previous) and previous != current), '版本标识无效或重复')
    pairs = [('current', current), ('previous', previous)] + [('protected', v) for v in pins]
    for name in {v for _, v in pairs if v}:
        path = Path(client['root'])/name
        private(path)
        item = db.execute("""SELECT d.resource FROM deliveries d JOIN resources r ON r.id=d.resource
                        WHERE d.client=? AND d.version=? AND (r.removed IS NULL OR ?!='framework')
                        ORDER BY d.rowid DESC LIMIT 1""", (cid,name,client['adapter'])).fetchone()
        if item:
            row = owned(db, client, item[0])
            check(not row['removed'] and row['path'] == str(path), '不能引用已回收或已更换的版本')
            if row['derived_from']:
                st = path.stat()
                ensure_identity(row, (st.st_dev, st.st_ino, st.st_uid))
            else:
                verify_target(row, path, client)
    # Replace the complete snapshot in one transaction. Keep legacy names even without a resource id.
    db.execute('DELETE FROM release_refs WHERE client=?', (cid,))
    db.executemany('INSERT INTO release_refs VALUES(?,?,?)', [(cid, r, n) for r,n in pairs if n])
    db.execute('UPDATE artifact_clients SET reported=?, report_generation=generation+1 WHERE id=?', (now, cid))


def describe(row):
    return dict(resource_id=row['id'], job_id=row['owner'], tool_id=row['tool'], revision=row['revision'],
                origin=row['origin'] or row['path'], path=row['path'], release=row['version'], derived_from=row['derived_from'],
                transferred=row['transferred'], removed=row['removed'], released=row['released'])


def deliver(db, client, row, version, at, evidence):
    check(not row['client'] and valid(version) and row['outcome'] == 'done', '制品已移交、版本不合法或构建未成功')
    target = Path(client['root'])/version
    check(not db.execute('SELECT 1 FROM deliveries WHERE client=? AND version=?', (client['id'], version)).fetchone(),
          '版本名称不可复用')
    db.execute('INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,NULL)',
               (row['id'], client['id'], row['path'], version, at, client['generation']+1, evidence))
    db.execute('UPDATE resources SET path=? WHERE id=?', (str(target), row['id']))


def mark_removed(db, client, row, at, *, historical=False):
    if row['version']:
        check(historical or client['reported'] and client['report_generation'] > row['handed'],
              '移交后须先报告完整版本引用')
        check(not db.execute('SELECT 1 FROM release_refs WHERE client=? AND version=?',
                             (client['id'], row['version'])).fetchone(), '当前、上一或受保护版本不能确认回收')
        path = Path(client['root'])/row['version']
        check(str(path) == row['path'] and absent(path), '运行目录仍存在或不匹配')
    db.execute('UPDATE resources SET removed=? WHERE id=? AND removed IS NULL', (at, row['id']))


COMMON = {'action', 'generation', 'request_id'}
SOURCE = {'resource_id', 'job_id', 'tool_id', 'revision'}
FIELDS = {
    'transfer': SOURCE | {'release'},
    'references': {'current', 'previous', 'protected'},
    'removed': SOURCE | {'release'},
    'core-reconcile': SOURCE | {'update', 'cleanup'},
    'core-references': set(),
    'sync': set(),
}


def mutate(db, client, state, base, data, now):
    action, cid = data['action'], client['id']
    check(action in FIELDS and data.keys() == COMMON | FIELDS[action], '操作或字段不符合接口约定')
    key = data['request_id']
    check(valid(key) and type(data['generation']) is int, '请求编号或修订号无效')
    fingerprint = digest(encode(data).encode())
    prior = db.execute('SELECT digest,result FROM artifact_events WHERE client=? AND request_id=?',
                       (cid, key)).fetchone()
    if prior:
        check(prior['digest'] == fingerprint, '请求编号已用于不同内容')
        return dict(json.loads(prior['result']), replayed=True)
    check(data['generation'] == client['generation'], '登记已变化，请查询后重新核对')
    # The project can report as soon as systemd-run exits, before the next monitor tick.
    # Settle from scheduler evidence in this transaction, after authentication and replay checks.
    if action in ('sync', 'transfer', 'removed', 'core-reconcile'):
        reconcile_open(state, db, project=client['project'])
    evidence = None
    if action == 'sync':
        from powerx_evidence import sync
        evidence = sync(db, client, base, now)
    elif action in ('core-reconcile', 'core-references'):
        from powerx_evidence import reconcile_core
        evidence = reconcile_core(db, client, base, data, now)
    elif action == 'references':
        check(not client['adapter'], '已绑定原生版本文件，请改用 sync')
        set_references(db, client, data, now)
    else:
        row = check_source(db, client, base, data)
        name = data['release']
        if action == 'transfer':
            check(valid(name), '版本标识无效')
            target = Path(client['root'])/name
            proof = verify_target(row, target, client)
            deliver(db, client, row, name, now, proof)
        elif action == 'removed':
            check(row['version'] and row['version'] == name, '须先移交并核对版本名称')
            if client['adapter']:
                from powerx_evidence import verify_retired
                verify_retired(client, name)
            mark_removed(db, client, row, now)
    if action == 'sync':
        db.execute("UPDATE artifact_clients SET checked=?, issue=NULL WHERE id=?", (now, cid))
    db.execute('UPDATE artifact_clients SET generation=generation+1 WHERE id=?', (cid,))
    result = dict(version=1, action=action, request_id=key, at=now, project=client['project'],
                  instance=client['instance'], component=client['component'], generation=client['generation']+1,
                  references=references(db, cid), replayed=False)
    if evidence:
        result['evidence'] = evidence
    rid = data.get('resource_id')
    if rid:
        result.update(describe(owned(db, client, rid)))
    db.execute('INSERT INTO artifact_events VALUES(?,?,?,?,?,?,?)',
               (cid, key, fingerprint, rid, action, now, encode(result)))
    return result


def dispatch(state, base, key, data):
    """Authenticated post-build protocol. Never infer a principal from a job id supplied by a caller."""
    check(isinstance(data, dict) and valid(data.get('action')), '请求格式无效')
    with registry(state, write=data['action'] != 'status') as db:
        client = authenticate(db, key)
        if data['action'] != 'status':
            return mutate(db, client, state, base, data, int(time.time()))
        check(data.keys() <= {'action','resource_id','job_id','release'} and len(data) <= 2, '查询只能指定一个标识')
        result = dict(version=1, action='status', project=client['project'], instance=client['instance'],
                      component=client['component'], root=client['root'], generation=client['generation'],
                      reported=client['reported'], references=references(db, client['id']))
        if 'resource_id' in data:
            result.update(describe(owned(db, client, data['resource_id'])))
        elif 'release' in data:
            check(valid(data['release']), '版本标识无效')
            rows = db.execute('SELECT resource FROM deliveries WHERE client=? AND version=? ORDER BY rowid DESC LIMIT 1',
                              (client['id'],data['release']))
            result['artifacts'] = [describe(owned(db,client,r[0])) for r in rows]
        elif 'job_id' in data:
            check(valid(data['job_id'], KEY), '调度编号无效')
            rows = db.execute("""SELECT r.id FROM resources r JOIN leases l ON l.resource=r.id AND l.job=r.owner
                LEFT JOIN deliveries d ON d.resource=r.id WHERE r.kind='artifact' AND r.owner=? AND l.project=?
                AND (d.client IS NULL OR d.client=?) ORDER BY r.created,r.id""",
                (data['job_id'], client['project'], client['id']))
            result['artifacts'] = [describe(owned(db, client, r[0])) for r in rows]
        return result


def overlay(db, rows, entries):
    """Apply ALL persistent references to inventory, including every child and enclosing resource."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='artifact_clients'").fetchone():
        return dict(clients=[], deliveries=[], events=[])
    clients, paths, delivered = {}, {}, {}
    for c in db.execute('SELECT id,project,instance,component,root,generation,reported,adapter,checked,issue FROM artifact_clients'):
        refs = references(db, c['id'])
        clients[c['id']] = dict(c, references=refs)
        for role, value in refs.items():
            for name in (value if role == 'protected' else [value]):
                if name:
                    paths.setdefault(Path(c['root'])/name, []).append(role)
    records = db.execute("""SELECT d.resource,d.origin,d.derived_from,d.client,d.version,d.transferred,r.path,r.removed,
                     r.revision,r.owner,r.tool,l.project FROM deliveries d JOIN resources r ON d.resource=r.id
                     JOIN leases l ON r.id=l.resource AND l.job=r.owner
                     WHERE r.removed IS NULL OR d.rowid IN
                     (SELECT rowid FROM deliveries ORDER BY rowid DESC LIMIT 500)
                     ORDER BY d.transferred DESC,d.rowid DESC""")
    for item in records:
        roles = paths.get(Path(item['path']), []) if not item['removed'] else []
        delivered[item['resource']] = dict(item, roles=roles)
        if not item['removed']:
            paths.setdefault(Path(item['path']), [])
    for entry in entries:
        item = delivered.get(entry['resource'])
        if item:
            entry.update(origin=item['origin'], roles=item['roles'], version=item['version'])
    labels = dict(current='当前运行版本', previous='上一回退版本', protected='受保护版本')
    ancestors = {ancestor for p in paths for ancestor in p.parents}
    for row in rows:
        path = Path(row['path'])
        match = next((p for p in (path, *path.parents) if p in paths), None)
        if match or path in ancestors:
            reasons = [labels[r] for r in paths.get(match, [])] or ['涉及项目运行目录，由项目工具核实']
            row.update(status='hold', risks=list(dict.fromkeys(reasons+row['risks'])))
    events = [json.loads(r[0]) for r in db.execute('SELECT result FROM artifact_events ORDER BY rowid DESC LIMIT 100')]
    return dict(clients=list(clients.values()), deliveries=list(delivered.values()), events=events)
