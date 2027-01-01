"""Read-only filesystem evidence for PowerX development releases and historical handoffs."""
from contextlib import contextmanager
from typing import NamedTuple
import fcntl
import sqlite3
import time
import uuid
import os
from pathlib import Path
import stat

from artifact_registry import (KEY, SHA, absent, check_source, decode, deliver, digest, encode, mark_removed,
                               owned, read_file, set_references, valid, validate_root, verify_target, mutate)
from resource_leases import check, registry, STORE
from build_config import private
from temporary_scan import directory, fingerprint

ARCHIVE = Path('/data/backups/migrations/PowerX')
# Pinned historical adapter only. Never use this path as a naming standard
# or infer new write/cleanup targets from the project health projection.
ROOT = Path('/data/runtime/powerx-home')
TX = r'[0-9]{8}-[0-9]{6}-dev-[0-9a-f]{32}'


def snapshot(component, root):
    check(absent(root/'pending.json'), 'Core 有待处理的切换')
    state = decode(read_file(root/'versions.json'))[component]
    pins = root/'protected.json'
    protected = [] if absent(pins) else decode(read_file(pins)).get(component, [])
    check(isinstance(state, dict) and isinstance(state.get('current'), dict)
          and (state.get('previous') is None or isinstance(state['previous'], dict)), 'Core 版本状态不完整')
    current = state['current']['name']
    previous = state['previous']['name'] if state.get('previous') else None
    check(valid(current) and (state.get('previous') is None or valid(previous)), 'Core 版本标识无效')
    with directory(root/'dev'/component) as fd:
        check(os.readlink('current', dir_fd=fd) == 'releases/'+current, 'Core 运行链接与版本记录不一致')
    internal = state.get('protected', [])
    check(isinstance(internal, list) and isinstance(protected, list)
          and all(valid(v) for v in internal+protected), 'Core 保护清单异常')
    return dict(current=current, previous=previous, protected=sorted(set(internal+protected)))


CORE_DEPLOY = '/data/workspace/X/XDocker/data/standalone/' + ROOT.name


class Layout(NamedTuple):
    project: str
    deployment: Path
    instance: str
    runtime: Path

    @property
    def config(self):
        return self.deployment/'instances'/self.instance


def layouts():
    # Explicit allowlist. A suggested name or a directory discovered on disk cannot select a layout.
    return (Layout('powerx-home', Path(CORE_DEPLOY), 'powerx-home', ROOT),
            Layout('powerx', Path(CORE_DEPLOY).parent/'powerx', 'default', ROOT.parent/'powerx'))


def registered_layout(index):
    directories = index.get('directories', {})
    candidates = [x for x in layouts() if x.project in index.get('names', {})
                  or str(x.deployment) in directories]
    if len(candidates) == 1:
        layout = candidates[0]
        if (layout.project in index.get('names', {})
                and set(directories.get(str(layout.deployment), ())) == {layout.project}):
            return layout


def verify_instance(layout):
    private(layout.runtime)
    check(read_file(layout.runtime/'instance.path', limit=512).strip() == os.fsencode(layout.config),
          '运行实例指向与登记不一致')
    with directory(layout.config.parent) as fd:
        check(os.listdir(fd) == [layout.instance], '需要核实唯一部署实例')
    with directory(layout.config):
        pass


def report_folders(state, index):
    """Evidence for display only. Never grant a lease, ownership or cleanup rights."""
    layout = registered_layout(index)
    if not layout:
        return {}
    try:
        verify_instance(layout)
        with registry(state) as db:
            clients = db.execute("""SELECT adapter,project,instance,component,root,dev,ino FROM artifact_clients
                WHERE adapter='core' AND project='PowerX' AND instance='dev'
                AND component IN ('backend','web-admin')""").fetchall()
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        return {}
    result = {}
    for client in clients:
        component = client['component']
        path = layout.runtime/('artifact-'+component)
        if (client['root'] != str(layout.runtime/'dev'/component/'releases')
                or any(set(index['directories'].get(str(p), []))-{layout.project} for p in (path, *path.parents))):
            continue
        try:
            with live_snapshot(client) as (refs, _):
                validate_root(client)
                with directory(Path(client['root'])/refs['current']):
                    pass
                private(path)
                result[str(path)] = (component, fingerprint(path.lstat()), layout.project)
        except (OSError, ValueError, RuntimeError, TypeError, AttributeError, KeyError):
            continue
    return result


def report_component(folders, row, hint):
    match = folders.get(row['path'])
    identity = row.get('identity')
    # Receipt creation and acknowledgement change mtime, not directory ownership.
    # Compare device, inode and UID only here, after live instance and release checks.
    if (match and row.get('kind') == 'artifact'
            and isinstance(identity, list) and len(identity) == 4 and all(type(n) is int for n in identity)
            and identity[:3] == match[1][:3]
            and not row.get('changedDuringScan') and not row.get('job')
            and row.get('project') in ('', match[2]) and not row.get('parent')
            and (not hint or hint.get('project') == match[2])):
        return match[0]


def transaction(name, component, candidate=False):
    check(valid(name, TX), '切换归档标识无效')
    raw = read_file(ARCHIVE/name/'switch.json')
    tx = decode(raw)
    results = ('unchanged','restored') if candidate else ('committed',)
    check(tx['archive'] == name and tx['component'] == component and tx['result'] in results,
          '归档组件或完成状态不符')
    return tx, digest(raw)


def reconcile_core(db, client, base, data, now):
    component = client['component']
    root = Path(client['root'])
    check(allowed('core', root, client['project'], client['instance'], component), '仅适用于 Core 开发实例')
    runtime = root.parents[2]
    with switch_lock(runtime):
        refs = snapshot(component, runtime)
        if data['action'] == 'core-references':
            set_references(db, client, refs, now)
            return None
        row = check_source(db, client, base, data)
        candidate = data['update'] == data['cleanup']
        up, first = transaction(data['update'], component, candidate)
        end, last = (up, first) if candidate else transaction(data['cleanup'], component)
        version = up['candidate']
        check(not row['client'] and up['action'] == 'update' and up['job_id'] == row['owner']
              and up['source_directory'] == row['path']
              and (candidate or (end['action'] == 'restore' and isinstance(end['updates'], list)
                   and up['archive'] in end['updates'] and version == end['retire']))
              and end['cleanup'] == 'removed' and end['cleanup_target'] == version,
              '移交与回收归档未形成同一条记录')
        check(row['tool'].startswith('job.') and valid(row['owner'], KEY) and valid(row['revision'], SHA)
              and version['name'] == 'dev-'+row['revision'][:12]+'-'+row['tool'][4:]
              and Path(row['path']).name == 'artifacts-'+row['tool'][4:] and version['provenance'] == 'matched'
              and version['source_sha256'] == version['upload_sha256'] == row['revision']
              and version['job_id'] == row['owner'] and version['tool_id'] == row['tool']
              and all(valid(version[k], SHA) for k in ('receipt_sha256','digest','id'))
              and (not row['receipt'] or row['receipt'] == version['receipt_sha256']), '历史制品身份不符')
        check(row['created'] <= up['started'] <= up['recorded'] <= end['recorded'] <= now+1
              and (candidate or up['recorded'] <= end['started'] <= end['recorded'])
              and row['released'] <= end['recorded'], '归档时间顺序异常')
        name = version['name']
        check(name not in (refs['current'], refs['previous'], *refs['protected']), 'Core 仍保留此版本')
        evidence = dict(update=up['archive'], cleanup=end['archive'], update_sha256=first, cleanup_sha256=last)
        deliver(db, client, row, name, int(up['recorded']), digest(encode(evidence).encode()))
        mark_removed(db, client, owned(db, client, row['id']), int(end['recorded']), historical=True)
        return evidence


PLUGIN = Path.home()/'.local/state/px-plugin/home'
SHARED = Path('/data/runtime/powerx-plugin/home')


def allowed(adapter, root, project, instance, component):
    if adapter == 'core':
        return (project == 'PowerX' and instance == 'dev' and component in ('backend', 'web-admin')
                and any(root == x.runtime/'dev'/component/'releases' for x in layouts()))
    return (adapter == 'framework' and instance == 'home' and component in ('backend','web-admin')
            and any(root == p/project/component/'code/versions' for p in (PLUGIN, SHARED)))


def plugin_state(base, client):
    doc = decode(read_file(base/'registration.json'))
    component = client['component']
    check(doc.get('schema') == 1 and doc.get('plugin_id') == client['project']
          and not doc.get('proposed_profile_sha256'), '插件登记不匹配或配置切换未完成')
    slot = doc['components'][component]
    check(not slot.get('pending') and not slot.get('retired'), '插件切换或回收未完成')
    refs = {}
    sources = {}
    for role in ('current', 'previous'):
        item = slot.get(role)
        if item is None:
            refs[role] = None
            continue
        sha = item['sha256']
        check(valid(sha, SHA) and valid(item['source_sha256'], SHA), '插件版本记录异常')
        refs[role] = sha
        sources[sha] = item['source_sha256']
    check(refs['current'] and slot.get('container'), '无已确认的运行版本')
    with directory(base/component/'code') as fd:
        check(os.readlink('current', dir_fd=fd) == 'versions/'+refs['current'], '插件运行链接与登记不匹配')
    with directory(base/component) as fd:
        pins = sorted(name[5:] for name in os.listdir(fd) if name.startswith('keep-'))
    check(all(valid(p, SHA) for p in pins), '插件保护标识无效')
    return dict(refs, protected=pins), sources


@contextmanager
def live_snapshot(client):
    root = Path(client['root'])
    adapter = client['adapter']
    check(allowed(adapter, root, client['project'], client['instance'], client['component']), '未启用只读适配器')
    if adapter == 'framework':
        home = root.parents[2]
        private(home)
        with directory(home) as fd:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            yield plugin_state(home, client)
    else:
        runtime = root.parents[2]
        with switch_lock(runtime):
            refs = snapshot(client['component'], runtime)
            slots = decode(read_file(runtime/'versions.json'))[client['component']]
            yield refs, {s['name']:s for s in [slots.get('current'),slots.get('previous')] if s}


@contextmanager
def switch_lock(runtime, *, exclusive=False):
    with directory(runtime) as parent:
        lock = os.open('.switch.lock', os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(lock, 'rb'):
            st = os.fstat(lock)
            check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid(), '切换锁异常')
            fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            legacy, standard = layouts()
            if runtime == standard.runtime:
                verify_instance(standard)
            elif runtime == legacy.runtime and not absent(runtime/'instance.path'):
                # Preserve archived stores which predate the instance marker.
                verify_instance(legacy)
            yield st


def verify_retired(client, name):
    with live_snapshot(client) as (refs, _):
        check(name not in (refs['current'], refs['previous'], *refs['protected']), '项目仍保留此版本')


def attach_core(db, client, base, version, entry, now):
    # Older runtime versions without the original build receipt remain protected by name.
    if not entry.get('job_id') or entry.get('provenance') != 'matched':
        return None
    tool = entry['tool_id']
    check(valid(tool, r'job\.[0-9a-f]{8}'), 'Core 工具号不合法')
    origin = base/('artifacts-'+tool[4:])
    item = db.execute("""SELECT id FROM resources WHERE owner=? AND tool=? AND path=?
                         AND kind='artifact' AND removed IS NULL""", (entry['job_id'],tool,str(origin))).fetchone()
    if not item:
        return None
    row = check_source(db, client, base, dict(resource_id=item[0], job_id=entry['job_id'],
                                            tool_id=tool, revision=entry['upload_sha256']))
    proof = verify_target(row, Path(client['root'])/version, client)
    check(proof == entry['receipt_sha256'] and entry['source_sha256'] == row['revision'], 'Core 回执摘要不符')
    deliver(db, client, row, version, now, proof)
    return row['id']


def attach_plugin(db, client, base, version, source, now):
    # Framework copies files into a separate staging area. Never reuse the build job as an artifact.
    root = Path(client['root'])
    candidates = db.execute("""SELECT r.*,l.project,l.source,l.started,l.heartbeat,l.released,l.outcome
        FROM resources r JOIN leases l ON r.id=l.resource AND r.owner=l.job
        WHERE r.kind='job' AND r.uid=? AND l.project=? AND r.revision=? AND l.released IS NOT NULL
        AND l.outcome='done' ORDER BY l.released DESC LIMIT 100""", (os.getuid(),client['project'],source))
    last = db.execute("""SELECT max(r.removed) FROM deliveries d JOIN resources r ON r.id=d.resource
                       WHERE d.client=? AND d.version=?""",(client['id'],version)).fetchone()[0]
    matches = []
    for row in candidates:
        if last and row['released'] <= last:
            continue
        tool = row['tool']
        if not valid(tool, r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'):
            continue
        path = root.parents[2]/'executions'/(tool+'.json')
        if absent(path):
            continue
        raw = read_file(path)
        trace = decode(raw)
        if trace.get('artifact_sha256') != version or trace.get('purpose') != 'home-'+client['component']:
            continue
        # Older execution receipts lack the resource id. Never ignore a newer, conflicting binding.
        check(trace['status'] == 'succeeded' and trace.get('finished_at') and trace['cleanup_pending'] is False
              and trace.get('xdocker_resource_id', row['id']) == row['id']
              and trace.get('xdocker_completion_pending', False) is False and not trace.get('registration_pending')
              and trace['project'] == row['project'] and trace['xdocker_job_id'] == row['owner']
              and trace['uid'] == row['uid'] and trace['source_sha256'] == source and trace['execution_id'] == tool
              and trace['identity'] == f"{row['dev']}:{row['ino']}" and valid(trace['task_id'], SHA)
              and trace['path'] == row['path'] == str(base/('job.'+trace['task_id'])), '插件回执与登记不符')
        matches.append((row,digest(raw)))
    if len(matches) != 1:
        return None  # Never guess which execution built a reused digest.
    row, proof = matches[0]
    path = root/version
    private(path)
    st = path.stat()
    rid = uuid.uuid4().hex
    db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
               (rid,str(path),st.st_dev,st.st_ino,st.st_uid,'artifact',row['owner'],now,source,row['tool']))
    db.execute('INSERT INTO leases VALUES(?,?,?,?,?,?,?,?)', (rid,row['owner'],row['project'],row['source'],
               row['started'],row['heartbeat'],row['released'],row['outcome']))
    db.execute('INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?)', (rid,client['id'],row['path'],version,
               now,client['generation']+1,proof,row['id']))
    return rid


def sync(db, client, base, now):
    attach = attach_core if client['adapter'] == 'core' else attach_plugin
    with live_snapshot(client) as (refs, sources):
        linked = []
        for name, evidence in sources.items():
            if not db.execute("""SELECT 1 FROM deliveries d JOIN resources r ON r.id=d.resource WHERE
                              d.client=? AND d.version=? AND r.removed IS NULL""", (client['id'],name)).fetchone():
                rid = attach(db, client, base, name, evidence, now)
                if rid:
                    linked.append(rid)
        set_references(db, client, refs, now)
        return dict(linked=linked)


def collect_registered(state, base):
    """Only enrolled scopes. The queued inventory refreshes references, never infers removal."""
    if not (state/STORE).exists():
        return []
    with registry(state) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='artifact_clients'").fetchone():
            return []
        clients = [r[0] for r in db.execute("SELECT id FROM artifact_clients WHERE adapter!=''")]
    warnings = []
    for cid in clients:
        now = int(time.time())
        try:
            with registry(state, write=True) as db:
                c = validate_root(db.execute('SELECT * FROM artifact_clients WHERE id=?', (cid,)).fetchone())
                mutate(db, c, state, base, dict(action='sync', request_id='inventory-'+uuid.uuid4().hex,
                                         generation=c['generation']), now)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, sqlite3.Error, RuntimeError):
            issue = '未核实最新版本，请检查项目锁、回执和目录，沿用上次保护记录'
            with registry(state, write=True) as db:
                db.execute('UPDATE artifact_clients SET issue=?,checked=? WHERE id=?', (issue,now,cid))
            warnings.append(issue)
    return warnings
