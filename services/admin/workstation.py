"""Local admission and metering. The admin API never accepts executable jobs."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

GIB = 1 << 30
DEFAULT = dict(tests=2, low=12, stop=8, warn=20, build=50, heavy=100, usage=80, pressure=10)
LIMITS = dict(tests=(1, 4), low=(8, 48), stop=(4, 32), warn=(1, 100),
              build=(2, 250), heavy=(3, 500), usage=(50, 95), pressure=(1, 50))
KINDS = ('build', 'pack', 'test', 'backup')
ACTIVE = "status IN ('waiting','running')"
CGROOT = Path('/sys/fs/cgroup')
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS samples(at INTEGER PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS usage(at INTEGER, layer TEXT, project TEXT, actor TEXT,
  rd INTEGER, wr INTEGER, cpu REAL, peak INTEGER);
CREATE INDEX IF NOT EXISTS time_usage ON usage(at);
CREATE TABLE IF NOT EXISTS jobs(id TEXT UNIQUE, project TEXT, source TEXT, kind TEXT,
  owner TEXT, scope TEXT, status TEXT, created INTEGER, started INTEGER, ended INTEGER,
  reason TEXT, code INTEGER, rd INTEGER, wr INTEGER, cpu REAL, peak INTEGER);
CREATE INDEX IF NOT EXISTS live_jobs ON jobs(status);
"""


def enabled(root):
    return (root/'enabled').is_file()


@contextmanager
def database(root, *, init=False, write=False):
    path = root/'usage.sqlite3'
    if not init and not path.is_file():
        raise RuntimeError('调度记录尚未就绪')
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        if init:
            path.chmod(0o600)
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
        with db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db


def policy(db):
    row = db.execute('SELECT value FROM settings WHERE id=1').fetchone()
    return json.loads(row[0]) if row else DEFAULT.copy()


def validate(values):
    if type(values) is not dict or values.keys() != LIMITS.keys():
        raise ValueError
    for key, (lo, hi) in LIMITS.items():
        if type(values[key]) is not int or not lo <= values[key] <= hi:
            raise ValueError
    if values['stop'] >= values['low'] or not values['warn'] < values['build'] < values['heavy']:
        raise ValueError


def latest(db):
    row = db.execute('SELECT data FROM samples ORDER BY at DESC LIMIT 1').fetchone()
    return json.loads(row[0]) if row else {}


def block(kind, sample, p, now):
    if not sample or not 0 <= now - sample['at'] <= 60:
        return '采样中断，等待新数据'
    if sample.get('boot') and sample['boot'] != Path('/proc/sys/kernel/random/boot_id').read_text().strip():
        return '系统已重启，等待新数据'
    if not sample.get('ready'):
        return '正在建立磁盘采样基线'
    if sample['free'] < p['stop']*GIB:
        return '可用内存过低，暂停全部新任务'
    if kind == 'test':
        return ''
    if sample['free'] < p['low']*GIB:
        return '可用内存不足，暂停重型任务'
    if sample['psi'] >= p['pressure']:
        return '磁盘阻塞，暂停重型任务'
    if sample['sustained'] > p['heavy']:
        return '磁盘响应持续过慢，暂停重型任务'
    if kind != 'backup' and sample['sustained'] > p['build']:
        return '磁盘响应持续过慢，暂停构建和打包'
    return ''


def warnings(sample, p, now):
    items = [block(k, sample, p, now) for k in KINDS]
    if sample:
        if sample['sustained'] > p['warn']:
            items.append('磁盘响应连续三个采样周期超出告警值')
        for path, used in sample['disks'].items():
            if used > p['usage']:
                items.append(f'{path} 使用率 {used:.1f}%，请检查可回收资源')
    return list(dict.fromkeys(filter(None, items)))


def identity(pid):
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    start = Path(f'/proc/{pid}/stat').read_text(errors='replace').rsplit(')', 1)[1].split()[19]
    return f'{pid}/{boot}/{start}'


def occupied(scope):
    if not scope:
        return False
    try:
        return 'populated 1' in (CGROOT/scope.lstrip('/')/'cgroup.events').read_text()
    except FileNotFoundError:
        return False


def reap(db, now):
    for row in db.execute('SELECT id,owner,scope FROM jobs WHERE '+ACTIVE).fetchall():
        try:
            if identity(int(row['owner'].split('/')[0])) == row['owner']:
                continue
        except (FileNotFoundError, ProcessLookupError):
            pass
        if occupied(row['scope']):
            db.execute("UPDATE jobs SET reason='主进程已退出，等待子进程结束' WHERE id=? AND reason=''", (row['id'],))
            continue
        db.execute("UPDATE jobs SET status='interrupted',ended=?,reason='任务进程已退出' WHERE id=?",
                   (now, row['id']))


def counters():
    import resource
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_inblock*512, r.ru_oublock*512, r.ru_utime+r.ru_stime, r.ru_maxrss*1024


class Job:
    def __init__(self, root, project, source, kind, scope='', key=None):
        if kind not in KINDS or any(not re.fullmatch(r'[\w.+@-]{1,80}', x) for x in (project, source)):
            raise ValueError('项目与来源仅支持短名称')
        self.root, self.kind, self.scope = root, kind, scope
        self.key = key or uuid.uuid4().hex
        self.info = (self.key, project, source, kind, identity(os.getpid()), scope)
        self.before = counters()

    def acquire(self, *, poll=False):
        """Reserve atomically. A timer poll must not park a process in the queue."""
        with database(self.root, write=True) as db:
            now = int(time.time())
            reap(db, now)
            p, sample = policy(db), latest(db)
            rows = db.execute('SELECT * FROM jobs WHERE '+ACTIVE+' ORDER BY rowid').fetchall()
            reason = block(self.kind, sample, p, now)
            previous = None
            slots = p['tests'] if self.kind == 'test' else 1
            for row in rows:
                if row['id'] == self.key:
                    previous = row
                elif (row['kind'] == 'test') == (self.kind == 'test'):
                    if row['status'] == 'running' or (not previous and not block(row['kind'], sample, p, now)):
                        slots -= 1
            if slots <= 0 and not reason:
                reason = '测试并发已满' if self.kind == 'test' else '等待构建、打包或备份完成'
            if reason and poll:
                return reason
            if not previous:
                db.execute("""INSERT INTO jobs(id,project,source,kind,owner,scope,created,status,reason)
                              VALUES(?,?,?,?,?,?,?,'waiting',?)""", (*self.info, now, reason))
            if not reason:
                db.execute("UPDATE jobs SET status='running',started=?,reason='' WHERE id=?", (now, self.key))
                self.before = counters()
            elif previous and previous['reason'] != reason:
                db.execute('UPDATE jobs SET reason=? WHERE id=?', (reason, self.key))
            return reason

    def finish(self, code, reason=''):
        rd, wr, cpu, peak = counters()
        status = 'interrupted' if reason or code < 0 else 'failed' if code else 'done'
        with database(self.root, write=True) as db:
            if self.scope:
                try:
                    others = (CGROOT/self.scope.lstrip('/')/'cgroup.procs').read_text().split()
                    if any(int(pid) != os.getpid() for pid in others):
                        db.execute("UPDATE jobs SET reason='等待同组子进程结束' WHERE id=?",(self.key,))
                        return
                except FileNotFoundError:
                    pass
            db.execute("""UPDATE jobs SET ended=?,status=?,code=?,reason=?,rd=?,wr=?,cpu=?,peak=?
                          WHERE id=? AND """+ACTIVE, (int(time.time()), status, code, reason,
                          rd-self.before[0], wr-self.before[1], cpu-self.before[2], peak, self.key))


def history(db, start, end, layer, q):
    if layer == 'job':
        src = "(SELECT ended AS at,project,source||' · '||kind AS actor,rd,wr,cpu,peak FROM jobs WHERE started IS NOT NULL)"
        params = []
    else:
        src = '(SELECT * FROM usage WHERE layer=?)'
        params = [layer]
    where = ' FROM '+src+" WHERE at>=? AND at<? AND instr(lower(project||' '||actor),lower(?))>0"
    params.extend((start, end, q))
    fields = 'sum(rd) rd,sum(wr) wr,round(sum(cpu),2) cpu,max(peak) peak'
    rows = db.execute('SELECT project,actor,'+fields+where+' GROUP BY project,actor ORDER BY wr DESC,rd DESC,cpu DESC LIMIT 100', params)
    projects = db.execute('SELECT project,'+fields+where+' GROUP BY project ORDER BY wr DESC,rd DESC LIMIT 100', params)
    step = 60 if end-start <= 3600 else 900 if end-start <= 86400 else 3600
    trend = db.execute('SELECT at- (at % ?) AS bucket,sum(wr) wr,sum(rd) rd'+where+' GROUP BY bucket ORDER BY bucket', [step,*params])
    return dict(rows=list(map(dict,rows)), projects=list(map(dict,projects)), step=step, trend=list(map(dict,trend)))


def register_workstation(app, state, audit):
    from flask import jsonify, request
    root = Path(state)/'workstation'
    route = '/api/resources/workstation'

    @app.get(route)
    def station_status():
        if not app.config.get('NATIVE_MODE') or not enabled(root):
            return jsonify(enabled=False)
        layer = request.args.get('layer', 'process')
        now = int(time.time())
        try:
            hours = int(request.args.get('hours', '1'))
            end = min(int(request.args.get('end', now+1)), now+1)
            if hours not in (1,6,24,168) or layer not in ('process','service','job') or end < now-604800:
                raise ValueError
        except ValueError:
            return jsonify(error='查询区间或类型无效'),400
        if not (root/'usage.sqlite3').is_file():
            return jsonify(error='调度记录尚未就绪'),503
        with database(root) as db:
            p, sample = policy(db), latest(db)
            alerts = warnings(sample,p,now)
            blocked = {k:block(k,sample,p,now) for k in KINDS}
            sample.pop('boot', None)
            jobs = db.execute("""SELECT id,project,kind,source,status,created,started,ended,reason,code,rd,wr,cpu,peak
                                 FROM jobs ORDER BY ended IS NULL DESC, rowid DESC LIMIT 100""")
            result = dict(enabled=True, at=now, sample=sample, alerts=alerts,
                          blocked=blocked, policy=p, limits=LIMITS,
                          writable=bool(app.config.get('NATIVE_OPERATIONS_ENABLED')), jobs=list(map(dict,jobs)),
                          since=db.execute('SELECT min(at) FROM samples').fetchone()[0])
            if request.args.get('history')=='1':
                start = end-hours*3600
                result['history'] = history(db,start,end,layer,request.args.get('q','')[:80])
                result['history']['device'] = dict(db.execute("""SELECT sum(json_extract(data,'$.rd')) rd,
                    sum(json_extract(data,'$.wr')) wr FROM samples WHERE at>=? AND at<?""",(start,end)).fetchone())
        return jsonify(result)

    @app.post(route+'/policy')
    def station_policy():
        if not (app.config.get('NATIVE_MODE') and enabled(root) and app.config.get('NATIVE_OPERATIONS_ENABLED')):
            return jsonify(error='当前实例未开放资源策略修改'),403
        body = request.get_json()
        try:
            if not isinstance(body,dict):
                raise ValueError
            validate(body.get('policy'))
        except ValueError:
            return jsonify(error='请检查取值范围、内存下限和磁盘阈值顺序'),400
        with database(root,write=True) as db:
            if body.get('previous') != policy(db):
                return jsonify(error='策略已变更，请重新读取后再保存'),409
            db.execute('INSERT OR REPLACE INTO settings VALUES(1,?)',(json.dumps(body['policy']),))
        audit('workstation.policy','workstation',json.dumps(body['policy']))
        return jsonify(ok=True)
