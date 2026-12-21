"""Local resource registry. Only the scheduler owns jobs. This module never removes files."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
import uuid

from build_config import private
from temporary_scan import directory, scheduler_key
from workstation import database, occupied

STORE = 'resources.sqlite3'
RENEW = 30
TTL = 90
TERMINAL = ('done', 'failed', 'interrupted')
SCHEMA = """
CREATE TABLE IF NOT EXISTS resources(
 id TEXT PRIMARY KEY, path TEXT NOT NULL, dev INTEGER, ino INTEGER, uid INTEGER, kind TEXT,
 owner TEXT, created INTEGER, revision TEXT, tool TEXT, removed INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS live_path ON resources(path) WHERE removed IS NULL;
CREATE INDEX IF NOT EXISTS live_jobs ON resources(owner) WHERE removed IS NULL AND kind='job';
CREATE TABLE IF NOT EXISTS leases(
 resource TEXT, job TEXT, project TEXT, source TEXT, started INTEGER, heartbeat INTEGER,
 released INTEGER, outcome TEXT, PRIMARY KEY(resource,job));
CREATE INDEX IF NOT EXISTS live_lease ON leases(job) WHERE released IS NULL;
CREATE INDEX IF NOT EXISTS recent_lease ON leases(started);
CREATE TABLE IF NOT EXISTS artifact_sources(
 resource TEXT PRIMARY KEY, receipt TEXT NOT NULL, parent_dev INTEGER, parent_ino INTEGER);
CREATE TABLE IF NOT EXISTS artifact_clients(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, instance TEXT NOT NULL, component TEXT NOT NULL,
 root TEXT UNIQUE NOT NULL, dev INTEGER, ino INTEGER, credential TEXT UNIQUE NOT NULL,
 adapter TEXT NOT NULL DEFAULT '', checked INTEGER, issue TEXT,
 generation INTEGER NOT NULL DEFAULT 0, reported INTEGER, report_generation INTEGER, UNIQUE(project,instance,component));
CREATE TABLE IF NOT EXISTS deliveries(
 resource TEXT PRIMARY KEY, client TEXT NOT NULL, origin TEXT NOT NULL, version TEXT NOT NULL,
 transferred INTEGER, generation INTEGER, evidence TEXT, derived_from TEXT);
CREATE INDEX IF NOT EXISTS delivery_scope ON deliveries(client,version);
CREATE TABLE IF NOT EXISTS release_refs(
 client TEXT, role TEXT, version TEXT, PRIMARY KEY(client,role,version));
CREATE TABLE IF NOT EXISTS artifact_events(
 client TEXT, request_id TEXT, digest TEXT, resource TEXT, action TEXT, at INTEGER,
 result TEXT, PRIMARY KEY(client,request_id));
CREATE INDEX IF NOT EXISTS by_resource ON artifact_events(resource,at);
CREATE TABLE IF NOT EXISTS managed_scratch(
 resource TEXT PRIMARY KEY, category TEXT, receipt TEXT, base_dev INTEGER, base_ino INTEGER);
CREATE TABLE IF NOT EXISTS retention_policy(id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS review_previews(
 token TEXT PRIMARY KEY, fingerprint TEXT, revision TEXT, expires INTEGER);
CREATE TABLE IF NOT EXISTS review_cases(
 id TEXT PRIMARY KEY, path TEXT, resource TEXT, identity TEXT, seal TEXT, category TEXT, project TEXT,
 size INTEGER, owner TEXT, reason TEXT, status TEXT, due INTEGER, changed INTEGER, queued TEXT,
 isolated TEXT, isolated_at INTEGER, mode TEXT, detail TEXT, version INTEGER);
CREATE INDEX IF NOT EXISTS review_action ON review_cases(status,queued);
CREATE TABLE IF NOT EXISTS review_log(
 id INTEGER PRIMARY KEY, at INTEGER, case_id TEXT, status TEXT, detail TEXT, owner TEXT, mode TEXT);
"""


def check(ok, message):
    if not ok:
        raise ValueError(message)


@contextmanager
def registry(state, *, create=False, write=False):
    private(state)
    path = state/STORE
    if create:
        fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR | os.O_NONBLOCK, 0o600)
        os.close(fd)
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
          and not st.st_mode & 0o077, '登记文件权限或类型异常')
    mode = 'rw' if create or write else 'ro'
    with closing(sqlite3.connect(path.as_uri()+'?mode='+mode, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        if create:
            db.executescript(SCHEMA)
        with db:
            db.execute('BEGIN IMMEDIATE' if mode == 'rw' else 'BEGIN')
            yield db


def current_job(state, runner_key=None):
    # The scheduler itself has not inherited the child environment. It must pass the same scope check.
    key = runner_key if runner_key is not None else os.getenv('XDOCKER_JOB_ID', '')
    group = Path('/proc/self/cgroup').read_text().strip().split('::')[-1]
    check(re.fullmatch('[0-9a-f]{32}', key) and group.endswith('/xdockerwork.slice/xdjob-'+key+'.scope'),
          '必须在调度任务内登记')
    with database(state) as db:
        job = db.execute("SELECT id,project,source FROM jobs WHERE id=? AND scope=? AND status='running'",
                         (key, group)).fetchone()
    check(job, '调度任务未运行')
    return dict(job)


def safe_label(value):
    return value if isinstance(value, str) and re.fullmatch(r'[\w./@+-]{1,128}', value) else ''


def inspect_resource(base, kind, path, owner, project, *, evidence=None):
    private(base)
    if kind == 'cache':
        check(path in (base/'go-cache', base/'powerx-core/go-cache'), '不支持的缓存路径')
    else:
        pattern = {'job': r'job\.[\w-]+', 'artifact': r'artifacts-[\w-]+'}.get(kind)
        check(pattern and path.parent == base and re.fullmatch(pattern, path.name), '不支持的资源路径')
    with directory(path) as fd:
        st = os.fstat(fd)
        check(st.st_uid == os.getuid() and not st.st_mode & 0o077, '资源目录必须为本人私有')
        identity = (st.st_dev, st.st_ino, st.st_uid)
        if kind == 'cache':
            return identity, '', ''
        name = '.home-task.json' if kind == 'job' else '.xdocker-receipt.json'
        handle = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(handle, 'rb') as stream:
            info = os.fstat(handle)
            check(stat.S_ISREG(info.st_mode) and info.st_uid == st.st_uid and info.st_nlink == 1
                  and info.st_size <= 1024**2, '资源回执无效')
            raw = stream.read(1024**2+1)
            check(len(raw) == info.st_size, '资源回执长度变化')
            data = json.loads(raw)
            if kind == 'artifact' and evidence is not None:
                parent = base.stat()
                evidence.extend((hashlib.sha256(raw).hexdigest(), parent.st_dev, parent.st_ino))
    check(isinstance(data, dict) and data.get('uid') == st.st_uid and data.get('project') == project
          and scheduler_key(data, path, st, info) == owner, '资源回执与任务不匹配')
    target = data.get('destination') if kind == 'artifact' else data.get('path') or data.get('workspace')
    check(target == str(path), '资源回执路径不符')
    if 'xdocker_job_id' in data:
        return identity, data.get('source_sha256', ''), data['execution_id']
    revision = data.get('sha256') or data.get('revision') or data.get('commit')
    return identity, safe_label(revision), safe_label(data.get('tool_id'))


def ensure_identity(resource, identity):
    check(tuple(resource[k] for k in ('dev','ino','uid')) == identity, '目录已更换，需人工复核')


def take(db, rid, job, now):
    db.execute("""INSERT INTO leases VALUES(?,?,?,?,?,?,NULL,NULL)
                  ON CONFLICT(resource,job) DO UPDATE SET heartbeat=excluded.heartbeat,
                  released=NULL,outcome=NULL""",
               (rid, job['id'], job['project'], job['source'], now, now))
    return rid


def register(state, base, kind, path, *, runner_key=None):
    """One reference per scheduler job. A cache has no exclusive project owner."""
    with registry(state, create=True) as db:
        job = current_job(state, runner_key)
        evidence = []
        identity, revision, tool = inspect_resource(base, kind, path, job['id'], job['project'], evidence=evidence)
        existing = db.execute('SELECT * FROM resources WHERE path=? AND removed IS NULL', (str(path),)).fetchone()
        now = int(time.time())
        if existing:
            ensure_identity(existing, identity)
            check(existing['kind'] == kind and (kind == 'cache' or existing['owner'] == job['id']),
                  '另一个任务已登记该目录')
            rid = existing['id']
            check(existing['tool'] == tool and (not existing['revision'] or existing['revision'] == revision),
                  '资源回执已变化')
            if revision and not existing['revision']:
                db.execute('UPDATE resources SET revision=? WHERE id=?', (revision, rid))
        else:
            rid = uuid.uuid4().hex
            db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                       (rid, str(path), *identity, kind, job['id'] if kind != 'cache' else None,
                        now, revision, tool))
        if kind == 'artifact':
            db.execute('INSERT OR IGNORE INTO artifact_sources VALUES(?,?,?,?)', (rid, *evidence))
            check(tuple(db.execute('SELECT receipt,parent_dev,parent_ino FROM artifact_sources WHERE resource=?',
                                  (rid,)).fetchone()) == tuple(evidence), '产物回执已变化')
        take(db, rid, job, now)
    if kind!='cache':
        import temporary_tracking as tracking
        try:
            tracking.registration(state,path,identity,kind,job)
        except tracking.ERRORS as exc:
            # The authoritative receipt has committed. Do not cause a retry or delay on journal failure.
            import sys
            print('XD_TEMPORARY_OBSERVATION_FAILED',type(exc).__name__,file=sys.stderr,flush=True)
    return rid


def operate(state, base, action, rid):
    """Borrow an existing artifact/cache, renew or drop only this job's reference."""
    with registry(state, write=True) as db:
        job = current_job(state)
        item = db.execute('SELECT * FROM resources WHERE id=? AND removed IS NULL', (rid,)).fetchone()
        check(item, '资源不存在或已收尾')
        now = int(time.time())
        if action == 'acquire':
            check(item['kind'] in ('artifact', 'cache'), '私有任务目录不能借用')
            if item['kind'] == 'artifact':
                check(Path(item['path']).parent == base, '已移交的制品请使用版本引用')
            owner = db.execute('SELECT project FROM leases WHERE resource=? AND job=?',
                               (rid, item['owner'])).fetchone()
            identity, revision, tool = inspect_resource(base, item['kind'], Path(item['path']),
                                                         item['owner'], owner['project'] if owner else '')
            ensure_identity(item, identity)
            check((revision, tool) == (item['revision'], item['tool']), '资源回执已变化')
            return take(db, rid, job, now)
        args = (now, rid, job['id'])
        if action == 'release':
            check(item['owner'] != job['id'], '自建目录随调度任务收尾')
            db.execute("""UPDATE leases SET released=?, outcome='released'
                          WHERE resource=? AND job=? AND released IS NULL""", args)
            check(db.execute('SELECT 1 FROM leases WHERE resource=? AND job=?', args[1:]).fetchone(),
                  '当前任务没有此引用')
        else:
            check(action == 'renew' and db.execute("""UPDATE leases SET heartbeat=? WHERE resource=?
                  AND job=? AND released IS NULL""", args).rowcount, '当前任务没有有效引用')
        return rid


@contextmanager
def retiring(state, base, rid, path):
    """Only the snapshot worker may confirm disposal of its exclusive, pinned scratch directory."""
    with registry(state, write=True) as db:
        job = current_job(state)
        row = db.execute("""SELECT * FROM resources WHERE id=? AND path=? AND kind='job'
                            AND owner=? AND removed IS NULL""", (rid, str(path), job['id'])).fetchone()
        refs = list(db.execute('SELECT job FROM leases WHERE resource=? AND released IS NULL', (rid,)))
        check(row and len(refs) == 1 and refs[0]['job'] == job['id'], '无法确认任务独占目录')
        identity, revision, tool = inspect_resource(base, 'job', path, job['id'], job['project'])
        ensure_identity(row, identity)
        check((revision, tool) == (row['revision'], row['tool']), '任务回执已变化')
    # No other job can acquire this private path. Never hold a write lock during filesystem I/O.
    yield
    check(not os.path.lexists(path), '任务目录仍存在')
    with registry(state, write=True) as db:
        db.execute('UPDATE resources SET removed=? WHERE id=? AND removed IS NULL', (int(time.time()), rid))


def _record_missing(db, base, fd, item):
    """ENOENT at this exact location is the only evidence accepted. No unlink, no traversal."""
    if item['removed'] is not None:
        return True
    path = Path(item['path'])
    check(path.parent == base and re.fullmatch(r'job\.[\w-]+', path.name), '任务根不匹配')
    try:
        os.stat(path.name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        db.execute('UPDATE resources SET removed=? WHERE id=? AND removed IS NULL',
                   (int(time.time()), item['id']))
        return True
    return False


# An isolated managed directory deliberately disappears from its original location.
# Only reclaim can confirm removal of such a directory.
ORDINARY_JOBS = """SELECT r.* FROM resources r JOIN leases l ON l.resource=r.id AND l.job=r.owner
                   WHERE r.kind='job' AND NOT EXISTS
                   (SELECT 1 FROM managed_scratch s WHERE s.resource=r.id)"""


def complete_job(state, base, rid, *, runner_key=None, expected_path=None):
    """Record a project tool's completed cleanup, including an idempotent retry by the owner."""
    private(base)
    with registry(state, write=True) as db, directory(base) as fd:
        job = current_job(state, runner_key)
        item = db.execute(ORDINARY_JOBS+' AND r.id=? AND r.owner=? AND l.project=?',
                          (rid, job['id'], job['project'])).fetchone()
        if expected_path is not None:
            return bool(item and item['path'] == str(expected_path) and _record_missing(db, base, fd, item))
        check(item, '当前任务未登记此独占工作目录')
        check(_record_missing(db, base, fd, item), '任务目录仍存在或已更换')
        return rid


def confirm_absent(state, base, key, path, rid):
    return complete_job(state, base, rid, runner_key=key, expected_path=path)


def finish_jobs(state, base, key=None):
    """Cover jobs shorter than one sample. The inventory may only reconcile released records."""
    if not (state/STORE).exists():
        return
    private(base)
    with registry(state, create=True) as db, directory(base) as fd:
        task = current_job(state, key)
        query = ORDINARY_JOBS+' AND r.removed IS NULL'
        if key is not None:
            rows = db.execute(query+' AND r.owner=? AND l.project=?', (task['id'], task['project']))
        else:
            check(task['project'] == 'XDocker' and task['source'] == 'inventory', '未取得盘点任务授权')
            rows = db.execute(query+""" AND l.released IS NOT NULL AND l.outcome IN (?,?,?)
                              AND NOT EXISTS (SELECT 1 FROM leases a WHERE a.resource=r.id
                                              AND a.released IS NULL)""", TERMINAL)
        for item in rows.fetchall():
            _record_missing(db, base, fd, item)


def reconcile(state):
    """Heartbeat from actual scope occupancy, never from a deadline alone."""
    if not (state/STORE).exists():
        return
    with registry(state, write=True) as db:
        reconcile_open(state, db)


def reconcile_open(state, db, *, project=None):
    """The monitor renews active jobs. A trusted project report can only settle its finished jobs."""
    query = 'SELECT DISTINCT job,project FROM leases WHERE released IS NULL'
    if project is None:
        pending = db.execute(query).fetchall()
    else:
        pending = db.execute(query+' AND project=?', (project,)).fetchall()
    if not pending:
        return
    now = int(time.time())
    with database(state) as jobs:
        for entry in pending:
            key = entry['job']
            job = jobs.execute('SELECT status,ended,scope FROM jobs WHERE id=? AND project=?',
                               (key, entry['project'])).fetchone()
            if not job or not job['scope'] or not job['scope'].endswith('/xdockerwork.slice/xdjob-'+key+'.scope'):
                continue
            if job['status'] in TERMINAL and job['ended'] and not occupied(job['scope']):
                db.execute('UPDATE leases SET released=?,outcome=? WHERE job=? AND project=? AND released IS NULL',
                           (job['ended'], job['status'], key, entry['project']))
            elif project is None and job['status'] == 'running' and occupied(job['scope']):
                db.execute('UPDATE leases SET heartbeat=? WHERE job=? AND project=? AND released IS NULL AND heartbeat<=?',
                           (now, key, entry['project'], now-RENEW))


def task_coverage(state, now):
    """Compare admission to actual evidence. Zero entries is not a claim of zero resources."""
    if not (state/'usage.sqlite3').is_file():
        return None
    with database(state) as db:
        tasks = [dict(r, kinds=[]) for r in db.execute("""SELECT id,project,source,kind,status,started
            FROM jobs WHERE started BETWEEN ? AND ? ORDER BY started DESC,rowid DESC LIMIT 2001""",
            (now-86400, now))]
    lookup = {t['id']: t for t in tasks[:2000]}
    if lookup and (state/STORE).is_file():
        with registry(state) as db:
            keys = list(lookup)
            for i in range(0, len(keys), 400):
                block = keys[i:i+400]
                for job, kind in db.execute("""SELECT DISTINCT l.job,r.kind FROM leases l
                      JOIN resources r ON l.resource=r.id WHERE l.job IN ("""+','.join('?'*len(block))+')', block):
                    lookup[job]['kinds'].append(kind)
    return dict(tasks=list(lookup.values()), limited=len(tasks)>2000, at=now)


def ledger_view(state, rows, now):
    """UI history is bounded. Inventory protections always include ALL outstanding references."""
    try:
        (state/STORE).lstat()
    except FileNotFoundError:
        return dict(at=now, entries=[], ready=False)
    with registry(state) as db:
        refs = {}
        for ref in db.execute('SELECT resource,heartbeat FROM leases WHERE released IS NULL'):
            group = refs.setdefault(ref['resource'], dict(active=0, uncertain=0))
            field = 'active' if 0 <= now-ref['heartbeat'] <= TTL else 'uncertain'
            group[field] += 1
        entries = []
        for item in db.execute("""SELECT l.*,r.path,r.kind,r.tool,r.revision,r.removed,r.owner
               FROM leases l JOIN resources r ON r.id=l.resource
               WHERE l.released IS NULL OR l.rowid IN
                 (SELECT rowid FROM leases WHERE released IS NOT NULL ORDER BY started DESC,rowid DESC LIMIT 500)
               ORDER BY l.released IS NULL DESC,l.started DESC,l.rowid DESC"""):
            entry = dict(item)
            entry.update(refs.get(item['resource'], dict(active=0, uncertain=0)))
            if not entry['released']:
                entry['outcome'] = 'active' if 0 <= now-entry['heartbeat'] <= TTL else 'uncertain'
            entries.append(entry)

        from artifact_registry import overlay
        lifecycle = overlay(db, rows, entries)
        matched = {}
        paths = [r['path'] for r in rows if r['kind'] in ('job', 'artifact')]
        for i in range(0, len(paths), 400):
            block = paths[i:i+400]
            for found in db.execute("""SELECT r.*,l.project,l.outcome,l.released
                    FROM resources r JOIN leases l ON r.id=l.resource AND r.owner=l.job
                    WHERE removed IS NULL AND r.path IN ("""+','.join('?'*len(block))+')', block):
                matched[found['path']] = found

    by_id = {r['id']: r for r in rows}
    for row in rows:
        root = row
        seen = set()
        while root['parent'] and root['path'] not in matched:
            check(root['id'] not in seen, '盘点目录关系异常')
            seen.add(root['id'])
            root = by_id[root['parent']]
        saved = matched.get(root['path'])
        if not saved:
            continue
        counts = refs.get(saved['id'], dict(active=0, uncertain=0))
        row['lease'] = dict(resource=saved['id'], **counts)
        blockers = []
        if list(root['identity'][:3]) != [saved[k] for k in ('dev','ino','uid')] or (
                root['job'] and root['job']['id'] != saved['owner']):
            blockers.append('登记与盘点身份不符，需重新核对')
        else:
            if not row['job']:
                row['job'] = dict(id=saved['owner'], project=saved['project'],
                                  status=saved['outcome'] or 'running', ended=saved['released'])
            if saved['released']:
                days = 7 if saved['kind'] == 'artifact' else int(saved['outcome'] != 'done')
                row['reviewAt'] = max(row.get('reviewAt') or 0, max(saved['released'], row['modified'])+days*86400)
                if row['reviewAt'] > now:
                    blockers.append('仍在保留期')
                if saved['outcome'] == 'interrupted':
                    blockers.append('任务中断，需核实现场')
        if counts['active']:
            blockers.insert(0, '仍有任务引用')
        if counts['uncertain']:
            blockers.insert(0, '续租中断，需核实使用者')
        if blockers:
            row['status'] = 'hold'
            row['risks'] = list(dict.fromkeys(blockers+row['risks']))
    return dict(at=now, entries=entries, ready=True, lifecycle=lifecycle)
