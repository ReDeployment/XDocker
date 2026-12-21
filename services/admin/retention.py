"""Human review, retention policy and bounded proposals. No file mutations on the HTTP path."""
import json
import os
from pathlib import Path
import re
import time
import uuid

from artifact_registry import absent, digest, encode, valid
from resource_leases import STORE, check, registry
from temporary_scan import DAY, directory, fingerprint

MINIMUM = dict(failedHours=24, mediaDays=3, reportDays=7, artifactDays=7, releases=5,
               backupDays=14, partialHours=24, isolationHours=24)
DEFAULT = dict(MINIMUM, revision=0, automatic=False, enabledAt=None)
ACTIVE = ('isolated', 'queued', 'working', 'uncertain')


def ready(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_cases'").fetchone()


def policy(db):
    if not ready(db):
        return DEFAULT.copy()
    row = db.execute('SELECT value FROM retention_policy WHERE id=1').fetchone()
    if not row:
        return DEFAULT.copy()
    config = json.loads(row[0])
    check(isinstance(config,dict) and config.keys() == DEFAULT.keys() and type(config['automatic']) is bool
          and type(config['revision']) is int and config['revision'] >= 0
          and (type(config['enabledAt']) is int if config['automatic'] else config['enabledAt'] is None),
          '策略记录异常，暂停处理')
    validate({k:config[k] for k in MINIMUM})
    return config


def validate(values):
    check(isinstance(values,dict) and values.keys() == MINIMUM.keys() and
          all(type(values[k]) is int and lo <= values[k] <= (8760 if k.endswith('Hours') else 365)
              for k,lo in MINIMUM.items()), '保留策略字段无效或超出范围')


def log(db, at, cid, status, detail, owner, mode='manual'):
    db.execute('INSERT INTO review_log(at,case_id,status,detail,owner,mode) VALUES(?,?,?,?,?,?)',
               (at, cid, status, detail, owner, mode))


def change_policy(state, previous, values=None, *, automatic=None):
    now = int(time.time())
    with registry(state, create=True) as db:
        config = policy(db)
        check(type(previous) is int and previous == config['revision'], '策略已变化，请刷新')
        if automatic is not None:
            check(type(automatic) is bool and values is None, '无效开关')
            check(config['automatic'] != automatic, '策略开关未变化')
            config.update(automatic=automatic, enabledAt=now if automatic else None)
        else:
            validate(values)
            config.update(values)
        config['revision'] += 1
        db.execute('INSERT OR REPLACE INTO retention_policy VALUES(1,?)', (encode(config),))
        log(db, now, '', 'policy', encode(config), '节点维护者' if automatic is not None else '控制台管理员')
        return config


def case_id(row):
    return digest(encode([row['path'],row['identity'][:3],(row.get('lease') or {}).get('resource')]).encode())[:32]


def public_case(r):
    case = {k:r[k] for k in ('id','path','resource','project','size','owner','reason','status','due','changed',
                              'category','queued','isolated','isolated_at','mode','detail','version')}
    if case['mode']=='handoff':
        from project_review import describe
        case['review'] = describe(json.loads(case['detail']))
        case['detail'] = case['review']['label']
    return case


def listing(db, now, report):
    config = policy(db)
    if not ready(db):
        return dict(policy=config,cases=[],logs=[])
    cases = [public_case(r) for r in db.execute("""SELECT * FROM review_cases WHERE status NOT IN ('closed','removed')
             OR rowid IN (SELECT rowid FROM review_cases ORDER BY changed DESC,rowid DESC LIMIT 200)
             ORDER BY changed DESC,rowid DESC""")]
    deadlines = removal_deadlines(db, report, config)
    for c in cases:
        if c['status'] == 'isolated':
            c['due'] = deadlines.get(c['id'])
        c['overdue'] = bool(c['status'] in ('retain','project','blocked') and c['due'] and c['due'] <= now)
    logs = [dict(r) for r in db.execute('SELECT * FROM review_log ORDER BY id DESC LIMIT 200')]
    return dict(policy=config,cases=cases,logs=logs)


def retention_due(row, config):
    """The job outcome and the payload type each impose a minimum, from the later timestamp."""
    job = row.get('job') or {}
    start = max(row['modified'], job.get('ended') or 0)
    delays = []
    if job.get('ended'):
        delays.append(0 if job.get('status') == 'done' else config['failedHours']*3600)
    if row.get('category') in ('media','report'):
        delays.append(config[row['category']+'Days']*DAY)
    if row['kind'] == 'artifact':
        delays.append(config['artifactDays']*DAY)
    return start + max(delays) if delays else None


def removal_deadlines(db, report, config):
    """Re-evaluate an isolation after a policy edit, including jobs aged out of the scheduler."""
    modified = dict(report.get('isolatedModified', {}))
    modified.update((row['path'], row['modified']) for row in report.get('rows', []))
    deadlines = {}
    for c in db.execute("""SELECT c.id,c.isolated,c.isolated_at,s.category,l.released,l.outcome
            FROM review_cases c JOIN managed_scratch s ON s.resource=c.resource
            JOIN resources r ON r.id=c.resource JOIN leases l ON l.resource=r.id AND l.job=r.owner
            WHERE c.status='isolated' AND r.removed IS NULL AND l.released IS NOT NULL
            AND l.outcome IN ('done','failed')"""):
        # A scan made by an older node may not know the payload's mtime until the next inventory.
        row = dict(kind='job', category=c['category'], modified=modified.get(c['isolated'], c['isolated_at']),
                   job=dict(status=c['outcome'], ended=c['released']))
        deadlines[c['id']] = max(c['isolated_at'] + config['isolationHours']*3600, retention_due(row, config))
    return deadlines


def annotate(report, history, now):
    """The preview model can only add blockers. Missing information never implies permission."""
    cases = {r['id']:r for r in history['cases']}
    config = history['policy']
    releases = {}
    for row in report.get('rows', []):
        if row['kind'] == 'release':
            releases.setdefault(Path(row['path']).parent,[]).append(row)
        if row.get('partialModified'):
            row['partialAt'] = row['partialModified']+config['partialHours']*3600
            row['status'] = 'hold'
            row['risks'] = ['未完成文件已到复查时间' if now>=row['partialAt'] else '未完成文件仍在保护期']+row['risks']
        if row.get('backupEvidence'):
            row['archive'] = '确认验收后至少保留 '+str(config['backupDays'])+' 天，按备份策略归档'
            row['status'] = 'hold'
            row['risks'] = ['需核实备份验收和恢复安排']+row['risks']
        cid = case_id(row)
        case = cases.get(cid)
        if case:
            row['case'] = dict(id=cid,status=case['status'],version=case['version'],due=case['due'])
        due = retention_due(row, config)
        if due:
            row['reviewAt'] = max(row.get('reviewAt') or 0,due)
        blockers = []
        if row.get('reviewAt') and row['reviewAt'] > now:
            blockers.append('仍在保留期')
        if case and case['status'] in ACTIVE:
            blockers.append('已进入处理流程')
        elif case and case['status'] in ('retain','project','blocked') and (not case['overdue'] or case.get('review')):
            blockers.append('人工保留或等待项目复核')
        lease = row.get('lease') or {}
        managed = bool(row.get('managed') and lease.get('resource') == row['managed']
                       and not lease.get('active') and not lease.get('uncertain'))
        if managed and report.get('warnings'):
            blockers.append('进程、挂载或目录核对不完整')
        if blockers:
            row['status'] = 'hold'
            row['risks'] = list(dict.fromkeys(blockers+row['risks']))
        row['eligible'] = bool(managed and row['kind']=='job' and not row['parent'] and row.get('seal')
                               and row['status']=='review' and (row.get('job') or {}).get('ended')
                               and row['job']['status'] in ('done','failed') and not blockers)
        row['next'] = ('isolate' if row['eligible'] else 'project' if row.get('job') or row['kind'] in
                       ('tree','release','artifact') else 'verify')
    # This is a conservative extra hold, never a determination that an older release can be removed.
    for group in releases.values():
        recent = sorted(group,key=lambda r:(-r['modified'],r['path']))[:config['releases']]
        for row in recent:
            row['status'] = 'hold'
            row['risks'] = list(dict.fromkeys(['近期发布保留范围（按同目录修改时间估算）']+row['risks']))


def history(state, report, now):
    if (state/STORE).exists():
        with registry(state) as db:
            result = listing(db,now,report)
    else:
        result = dict(policy=DEFAULT.copy(),cases=[],logs=[])
    annotate(report,result,now)
    return result


def preview_fingerprint(report, result, config):
    rows = {r['id']:r for r in report['rows']}
    inputs = []
    for item in result['items']:
        r = rows[item['id']]
        inputs.append([r['path'],r['identity'],r.get('seal'),r.get('case'),r.get('lease'),r.get('job'),
                       r.get('eligible'),item['status'],item['risks'],item.get('overlap',False)])
    return digest(encode([report['revision'],config['revision'],inputs]).encode())


def proposal(state, report, result, config, now):
    token = uuid.uuid4().hex
    with registry(state,create=True) as db:
        db.execute('DELETE FROM review_previews WHERE expires<=?', (now,))
        db.execute('DELETE FROM review_previews WHERE rowid IN (SELECT rowid FROM review_previews ORDER BY rowid DESC LIMIT -1 OFFSET 199)')
        db.execute('INSERT INTO review_previews VALUES(?,?,?,?)',
                   (token, preview_fingerprint(report,result,config), report['revision'], now+300))
    result.update(token=token, expires=now+300)
    return result


def require_unchanged(row):
    if row['kind']=='file':
        path = Path(row['path'])
        with directory(path.parent) as fd:
            check(fingerprint(os.stat(path.name,dir_fd=fd,follow_symlinks=False))==row['identity'],
                  '文件发生变化，请重新盘点')
        return
    with directory(Path(row['path'])) as fd:
        check(fingerprint(os.fstat(fd)) == row['identity'], '目录发生变化，请重新盘点')


def record(db, row, decision, now, owner, reason, days, *, mode='manual'):
    cid = case_id(row)
    old = db.execute('SELECT * FROM review_cases WHERE id=?',(cid,)).fetchone()
    check((old['version'] if old else 0) == (row.get('case') or {}).get('version',0), '复核记录已变更')
    check(not old or old['status'] not in ACTIVE, '该项正在处理或等待核实')
    from review_guard import related
    check(not any(related(row['path'], r[0]) for r in db.execute(
          "SELECT path FROM review_cases WHERE status='project' AND mode='handoff'")),
          '此范围已有项目复核单，请在项目复核中处理')
    queued = 'isolate' if decision == 'isolate' else ''
    if queued:
        check(row['kind']=='job' and row.get('eligible'), '当前不符合隔离条件')
    require_unchanged(row)
    job = row.get('job') or {}
    values = (cid,row['path'],(row.get('lease') or {}).get('resource'),encode(row['identity']),
              row.get('seal'),row.get('category') or row['kind'],job.get('project') or row.get('project',''),
              row['size'],owner,reason,'queued' if queued else decision,None if queued else now+days*DAY,now,queued,
              None,None,mode,'等待重新盘点和核验' if queued else '已登记',1 if not old else old['version']+1)
    db.execute('INSERT OR REPLACE INTO review_cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',values)
    log(db,now,cid,decision,reason,owner,mode)
    return cid


def decision_fields(body):
    owner, reason, days = body['owner'],body['reason'],body['days']
    check(isinstance(owner,str) and re.fullmatch(r'[\w.@+-]{1,64}',owner)
          and isinstance(reason,str) and 2 <= len(reason.strip()) <= 180 and reason.isprintable()
          and type(days) is int and 1 <= days <= 365, '需填写负责人、原因和 1 至 365 天的复查期限')
    return owner,reason.strip(),days


def consume(db,report,result,config,body,now):
    ticket = db.execute('SELECT * FROM review_previews WHERE token=?',(body['token'],)).fetchone()
    check(ticket and ticket['revision']==report['revision'] and now<ticket['expires']<=now+300
          and ticket['fingerprint']==preview_fingerprint(report,result,config)
          and policy(db)['revision']==config['revision'], '预览已使用、过期或状态已变化，请重新预览')
    db.execute('DELETE FROM review_previews WHERE token=?',(body['token'],))


def decide(state, report, result, config, body, now):
    action = body['decision']
    check(valid(body['token']) and action in ('retain','project','isolate'), '请选择有效处理方式')
    owner, reason, days = decision_fields(body)
    check(not any(it.get('overlap') for it in result['items']), '父子目录请分开复核，不能重复处理')
    rows = {r['id']:r for r in report['rows']}
    with registry(state,write=True) as db:
        consume(db,report,result,config,body,now)
        for item in result['items']:
            record(db,rows[item['id']],action,now,owner,reason,days)
    return dict(count=len(result['items']),queued=action=='isolate')


def transition(db, case, status, now, detail, **changes):
    check(set(changes) <= {'queued','isolated','isolated_at','due','mode','seal'}, '处理字段无效')
    updates = dict(changes,status=status,changed=now,detail=detail,version=case['version']+1)
    fields = ','.join(k+'=?' for k in updates)
    check(db.execute('UPDATE review_cases SET '+fields+' WHERE id=? AND version=?',
                     (*updates.values(),case['id'],case['version'])).rowcount, '处理记录已更新')
    log(db,now,case['id'],status,detail,case['owner'],changes.get('mode',case['mode']))


def case_action(state, body, now, report=None):
    op, cid = body['operation'],body['id']
    check(valid(cid,r'[a-f0-9]{32}') and type(body['version']) is int, '记录编号或版本无效')
    with registry(state,write=True) as db:
        c = db.execute('SELECT * FROM review_cases WHERE id=?',(cid,)).fetchone()
        check(c and c['version'] == body['version'], '复核记录已更新，请刷新')
        check(c['mode']!='handoff', '项目复核单请在项目复核中处理，需要原项目回执')
        if op in ('restore','purge'):
            check(c['status']=='isolated' and c['isolated'] and c['isolated_at'], '当前未隔离')
            if op=='purge':
                due = removal_deadlines(db, report or {}, policy(db)).get(cid)
                check(due and now >= due, '任务、文件或隔离保护期尚未结束，或归属待核实')
            transition(db,c,'queued',now,'等待重新核验',queued=op,mode='manual')
        elif op=='cancel':
            check(c['status']=='queued','仅可取消尚未执行的请求')
            transition(db,c,'isolated' if c['isolated'] else 'retain',now,'已取消申请',queued='',mode='manual',due=now+DAY)
        elif op=='close':
            check(c['status'] in ('retain','project','blocked') and absent(Path(c['path'])),
                  '路径仍在或记录尚未完成复核')
            transition(db,c,'closed',now,'仅确认原路径已不存在，未认定释放空间',queued='',due=None)
        else:
            raise ValueError('不支持的操作')
    return dict(queued=op in ('restore','purge'),count=1)
