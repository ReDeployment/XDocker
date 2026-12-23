"""Per-project inbox in the existing review ledger. No filesystem actions on project resources."""
import json
from pathlib import Path
import socket
import sqlite3
import time
import uuid

from artifact_registry import KEY, encode, valid
from host_metrics import read_json
from resource_leases import STORE, check, ledger_view, registry
import retention
import review_access as access
import review_guard as guard
import temporary_tracking as tracking


LABELS = {'open':'待领取', 'claimed':'复核中', 'keep':'建议保留', 'partial':'建议部分回收',
          'all':'建议整体回收', 'authorized':'已单独授权，待项目复查', 'prepared':'等待项目回执',
          'withdrawn':'已撤回并保留', 'done':'回执已核实', 'blocked':'执行前核验受阻'}
ANSWERS = ('keep','partial','all')
WINDOW = 300
PREPARED = 120
ERRORS = (ValueError, TypeError, KeyError, OSError, RuntimeError, sqlite3.Error)


def describe(flow):
    public = {k:flow[k] for k in ('phase','executor','manual','verdict','targets','evidence','issued',
              'expires','target','receipt','completed','events','workspace','projectName','blocker','notes','forwarded') if k in flow}
    public['label'] = LABELS[flow['phase']]
    public['items'] = [{k:i[k] for k in ('id','path','size','kind','category','resource')} for i in flow['items']]
    return public


class Context:
    """One consistent, bounded inventory view. Only IDs are ever accepted from a client."""
    def __init__(self, state, report, reviews, now):
        self.state, self.report, self.reviews, self.now = state, report, reviews, now
        self.lifetime = 6*3600+900
        self.projects, self.index = access.catalog(state)
        self.clients = access.active(state,self.projects)
        self.rows = {r['id']:r for r in report.get('rows',[])}
        self.gaps = []
        if any(c.get('review',{}).get('phase') in ('all','partial','authorized') for c in reviews['cases']):
            health = tracking.summary(state,report)
            watch = health['watch']
            if (not health.get('ready') or not watch.get('running') or watch.get('gaps')
                    or max(watch.get('lost') or 0,health.get('limited') or 0)>(health.get('scan') or 0)):
                self.gaps.append('实时追踪中断或存在缺口')
            try:
                status = read_json(state/'temporary-state.json')
            except FileNotFoundError:
                status = {}
            if status.get('started') or status.get('requested') or status.get('error'):
                self.gaps.append('本轮盘点尚未完成或失败')

    def row(self, item):
        if item['kind']=='file':
            files, _ = tracking.file_preview(self.state,self.report,self.reviews,[item['id']])
            return files['rows'][0]
        return self.rows.get(item['id'])

    def owners(self, row):
        path = Path(row['path'])
        projects = next((self.index['directories'][str(p)] for p in (path,*path.parents)
                         if str(p) in self.index['directories']), [])
        raw = (row.get('job') or {}).get('project')
        if not raw and row['kind']=='file':
            raw = row.get('project')
        owner = self.index['links'].get(raw,raw)
        if owner:
            check(not projects or owner in projects, '任务和登记目录归属不一致，请先核实')
            return [owner]
        return projects

    def blockers(self, flow, item, case):
        why = self.gaps+guard.reasons(self,flow,item)
        if self.now>=case['due'] or self.now<flow['issued']:
            why.append('已到复查期限或节点时间异常，需重新复核')
        if flow['phase']=='authorized' and (self.now>=flow['expires']
                or flow['revision']!=self.report.get('revision')
                or flow['policy']!=self.reviews['policy']['revision']):
            why.append('授权已过期或盘点、保留策略已变化')
        try:
            for member in (flow['items'][0],item):
                owners = self.owners(self.row(member))
                check(not owners or flow['project'] in owners, '项目归属有变化')
            with registry(self.state) as db:
                if guard.registered(db,item['path']):
                    why.append('存在独立登记、版本根或关联资源')
        except ERRORS:
            why.append('无法核实范围或登记信息')
        return list(dict.fromkeys(why))


def current_context(state):
    now = int(time.time())
    report = read_json(state/'temporary.json')
    ledger_view(state,report['rows'],now)
    tracking.protect_changes(state,report)
    reviews = retention.history(state,report,now)
    return Context(state,report,reviews,now)


def choices(flow):
    ids = flow.get('targets',[])
    if flow['phase'] in ('authorized','prepared','done'):
        ids = [flow['target']]
    return [i for i in flow['items'] if i['id'] in ids]


def display(state, report, reviews, now):
    """UI diagnostics cannot approve anything. Admin and holder each repeat the checks."""
    ctx = Context(state,report,reviews,now)
    reviews['projects'] = [{k:v for k,v in p.items() if k not in ('stamp','directory')} for p in ctx.projects.values()]
    reviews['node'] = socket.gethostname()
    cases = {r['id']:r for r in reviews['cases'] if r.get('review') and r['status']=='project'}
    if not cases:
        return
    with registry(state) as db:
        saved = {r['id']:dict(r) for r in db.execute(
            "SELECT * FROM review_cases WHERE mode='handoff' AND status='project'")}
    for cid,c in cases.items():
        check(cid in saved and saved[cid]['version']==c['version'], '项目复核记录已变更')
        flow = json.loads(saved[cid]['detail'])
        view = c['review']
        project = ctx.projects.get(c['project'],{})
        view['connected'] = bool(project.get('executors'))
        # Don't send an old assignment to a newly registered directory with the same project ID.
        view['projectChanged'] = project.get('stamp') != flow['stamp']
        if not view['projectChanged']:
            view['directory'] = project['directory']
        view['expired'] = bool(flow.get('expires') and now>=flow['expires'])
        view['checks'] = []
        if flow['items'][0]['kind']!='file':
            original = flow['items'][0]
            row = ctx.rows.get(original['id'])
            view['stale'] = not row or row.get('changedSinceScan') or guard.signature(row)!=original['signature']
        for item in flow['items']:
            row = ctx.rows.get(item['id'])
            if row and item['path']==row['path']:
                row['projectReview'] = cid
                row['eligible'] = False
        if flow['phase'] in ('partial','all','authorized'):
            view['checks'] = [dict(id=i['id'], reasons=ctx.blockers(flow,i,c)) for i in choices(flow)]


def event(flow, now, actor, text):
    flow['events'] = (flow.get('events',[])+[dict(at=now, actor=actor, text=text)])[-30:]


def save(db,c,flow,now,actor,detail,*,status='project'):
    event(flow,now,actor,detail)
    check(db.execute("""UPDATE review_cases SET detail=?, mode='handoff', project=?, status=?, changed=?,
              version=version+1 WHERE id=? AND version=? AND status='project'""",
              (encode(flow),flow['project'],status,now,c['id'],c['version'])).rowcount, '复核单已变化')
    retention.log(db,now,c['id'],status,flow['project']+' · '+detail,actor,'handoff')
    return dict(count=1, id=c['id'], version=c['version']+1, phase=flow['phase'])


def assign(state, report, selection, result, reviews, body, now):
    """Fold related selections, reserve entire subtrees and atomically consume the preview."""
    check(valid(body['token'],KEY) and body['confirmed'] is True, '请核对项目归属并确认范围')
    owner, reason, days = retention.decision_fields(body)
    ctx = Context(state,report,reviews,now)
    project = body['project']
    check(isinstance(project,str) and project in ctx.projects,'请选择已启用的主项目')
    info = ctx.projects[project]
    check(not any(it.get('changed') for it in result['items']), '资源已变化，请重新盘点')
    selected = {r['id']:r for r in selection['rows']}
    plans = []
    for entry in result['items']:
        if entry.get('overlap'):
            continue
        root = selected[entry['id']]
        path = root['path']
        members = [root]+[r for r in ctx.rows.values() if r['path'].startswith(path+'/')]
        for row in members:
            check(not row.get('managed') and not row.get('reserved'),'托管和隔离内容须走原有回收流程')
            owners = ctx.owners(row)
            check(not owners or project in owners,'所选范围涉及其他项目，请按登记归属分别复核')
        flow = dict(phase='open', issued=now, project=project, projectName=info['name'], stamp=info['stamp'],
                    workspace=info['workspace'], items=[guard.pin(r) for r in members])
        plans.append((root,flow))
    ids = []
    with registry(state,write=True) as db:
        retention.consume(db,selection,result,reviews['policy'],body,now)
        pending = list(db.execute("SELECT * FROM review_cases WHERE status NOT IN ('closed','removed')"))
        for root,flow in plans:
            for other in pending:
                if not guard.related(root['path'],other['path']):
                    continue
                check(other['id']==retention.case_id(root) and other['status'] in ('retain','project','blocked')
                      and (other['mode']!='handoff' or other['status']=='retain'),
                      '范围内已有未完成的处理记录，请先查看原单')
            cid = retention.record(db,root,'project',now,owner,reason,days)
            c = db.execute('SELECT * FROM review_cases WHERE id=?',(cid,)).fetchone()
            save(db,c,flow,now,'控制台管理员','已确认项目归属并建单，仅请求复核')
            ids.append(cid)
    return dict(count=len(ids),ids=ids)


def request_case(db, body):
    check(valid(body.get('id'),KEY) and type(body.get('version')) is int, '复核编号或版本无效')
    c = db.execute("SELECT * FROM review_cases WHERE id=? AND mode='handoff'",(body['id'],)).fetchone()
    check(c and c['version']==body['version'] and c['status']=='project','复核单不存在、已处理或版本过期')
    return c,json.loads(c['detail'])


def valid_notes(values, fields):
    return isinstance(values,dict) and set(values)==fields and all(
        isinstance(v,str) and v.isprintable() and 2<=len(v.strip())<=180 for v in values.values())


def respond(flow, data):
    check(set(data)=={'verdict','targets','evidence'}, '请提供结论、范围和依据')
    verdict, targets, evidence = data['verdict'],data['targets'],data['evidence']
    allowed = {i['id'] for i in flow['items'][1:]}
    check(verdict in ANSWERS and isinstance(targets,list) and all(isinstance(k,str) and k in allowed for k in targets)
          and len(set(targets))==len(targets) and (1<=len(targets)<=20 if verdict=='partial' else not targets),
          '部分回收须指定 1 至 20 个本单子目录，其他结论须留空')
    fields = {'purpose','code','usage','recovery'}
    check(valid_notes(evidence, fields),
          '请逐项说明用途、代码状态、占用与回退、可重建依据，每项 2 至 180 字')
    flow.update(phase=verdict,verdict=verdict,evidence=evidence,
                targets=[flow['items'][0]['id']] if verdict=='all' else targets)
    selected = choices(flow)
    check(not any(guard.related(a['path'],b['path']) for n,a in enumerate(selected) for b in selected[n+1:]),
          '建议范围不能同时包含父子目录')
    return LABELS[verdict]+' · '+evidence['purpose']


def verify_authority(ctx, c, flow, item):
    problems = ctx.blockers(flow,item,c)
    check(not problems,'暂不能处理：'+'、'.join(problems))
    return ctx.reviews['policy']['revision']


def revalidate(db, ctx, flow, item, policy):
    check(retention.policy(db)['revision']==policy and not guard.registered(db,item['path'])
          and read_json(ctx.state/'temporary.json')['revision']==ctx.report['revision'],
          '策略、登记或盘点状态已改变')
    guard.unchanged(item,ctx.row(item))
    projects, _ = access.catalog(ctx.state)
    key = access.active(ctx.state,projects).get(flow['client'])
    check(key and key['stamp']==flow['stamp'] and key['project']==flow['project'], '凭据已撤销或归属变化')


def admin(state, body, now):
    """Administrators may relay a response, never mint a project signature or receipt."""
    op,data = body['operation'],body['data']
    check(isinstance(data,dict),'复核请求格式错误')
    if op=='authorize':
        check(set(data)=={'target','confirm','revision'} and data['confirm'] is True,
              '须单独确认一个项目处理范围')
        ctx = current_context(state)
        check(ctx.report['revision']==data['revision'], '盘点已更新，请刷新')
        with registry(state) as db:
            c,flow = request_case(db,body)
        check(flow['phase'] in ('partial','all') and not flow.get('manual'),'需要工具核实后回复')
        item = next((i for i in choices(flow) if i['id']==data['target'] and type(i['id']) is type(data['target'])),None)
        check(item,'超出项目建议的范围')
        policy = verify_authority(ctx,c,flow,item)
    with registry(state,write=True) as db:
        c,flow = request_case(db,body)
        phase = flow['phase']
        actor = '控制台管理员'
        if op=='forwarded':
            # A local delivery note leaves the already copied prompt and claim version valid.
            check(not data and phase=='open' and now<c['due'], '仅未领取且未超期的复核单可标记转发')
            projects, _ = access.catalog(state)
            check(projects.get(c['project'],{}).get('stamp')==flow['stamp'],
                  '项目登记已变化，请刷新记录后核对归属')
            if not flow.get('forwarded'):
                detail = '管理员确认已转发，只等待回复'
                flow['forwarded'] = now
                event(flow,now,actor,detail)
                check(db.execute("""UPDATE review_cases SET detail=?,changed=?
                      WHERE id=? AND version=? AND status='project'""",
                      (encode(flow),now,c['id'],c['version'])).rowcount, '复核单已变化')
                retention.log(db,now,c['id'],'project',flow['project']+' · '+detail,actor,'handoff')
            return dict(count=1,id=c['id'],version=c['version'],phase=phase)
        if op=='withdraw':
            check(not data and (phase!='prepared' or now>=flow['expires']), '项目正在处理，须等待回执或执行时限结束')
            flow.update(phase='withdrawn')
            return save(db,c,flow,now,actor,'已撤回，未确认回收，继续保留',status='retain')
        if op=='relay':
            check(phase=='open' and now<c['due'] and isinstance(data.get('executor'),str)
                  and data['executor'] in access.EXECUTORS,
                  '仅未领取且未超期的复核单可转录')
            projects, _ = access.catalog(state)
            check(projects.get(c['project'],{}).get('stamp')==flow['stamp'],
                  '项目登记已变化，请刷新记录后核对归属')
            if 'notes' in data:
                check(valid_notes(data['notes'], {'retained','risks'}),
                      '请说明保留范围和待核实风险，每项 2 至 180 字')
                flow['notes'] = data['notes']
            flow.update(executor=data['executor'],manual=True)
            detail = '人工转录 · '+access.EXECUTORS[data['executor']]+' · '+respond(
                flow,{k:v for k,v in data.items() if k not in ('executor','notes')})
        elif op=='reopen':
            check(not data and phase not in ('open','prepared') and now<c['due'],'当前复核单不能退回')
            for name in ('client','executor','verdict','targets','evidence','notes','forwarded','manual','target','expires','revision','policy','blocker'):
                flow.pop(name,None)
            flow.update(phase='open')
            detail = '已退回待领取，原回复和授权失效'
        elif op=='authorize':
            revalidate(db,ctx,flow,item,policy)
            flow.update(phase='authorized',target=item['id'],expires=min(now+WINDOW,c['due']),
                        revision=ctx.report['revision'],policy=policy)
            detail = '限原项目工具在授权期内复查单项 '+str(item['id'])+'，不含其他路径'
        else:
            raise ValueError('未知的复核操作')
        return save(db,c,flow,now,actor,detail)


def project_case(db, key, cid):
    check(valid(cid,KEY),'复核编号无效')
    c = db.execute("""SELECT * FROM review_cases WHERE mode='handoff' AND id=? AND project=?""",
                   (cid,key['project'])).fetchone()
    check(c,'无权查看该复核单')
    flow = json.loads(c['detail'])
    check(flow['stamp']==key['stamp'],'项目登记已变化，请重新建单')
    return c,flow


def card(c, flow):
    return dict(id=c['id'], version=c['version'], project=c['project'], path=c['path'],
                owner=c['owner'], due=c['due'], reason=c['reason'], **describe(flow))


def dispatch(state, client, body):
    """Local JSON protocol. CLI does not accept paths, project overrides or self-declared actors."""
    action = body.get('action')
    fields = {'list':set(), 'show':{'id'}, 'claim':{'id','version'}, 'release':{'id','version'},
              'reply':{'id','version','verdict','targets','evidence'}, 'preflight':{'id','version','target'},
              'removed':{'id','version','target','execution','identity','receipt','removed_at'}}
    check(isinstance(action,str) and set(body)-{'action'}==fields.get(action),'无效复核操作或字段')
    projects, _ = access.catalog(state)
    key = access.authenticate(state,client,projects)
    actor = access.EXECUTORS[key['executor']]
    now = int(time.time())
    if action=='list' and not (state/STORE).exists():
        return dict(project=key['project'], executor=key['executor'], cases=[])
    with registry(state) as db:
        if action=='list':
            cases = []
            for c in db.execute("""SELECT * FROM review_cases WHERE mode='handoff' AND project=?
                       AND status='project' ORDER BY due,id""",(key['project'],)):
                flow = json.loads(c['detail'])
                if flow['stamp']==key['stamp'] and (flow.get('client')==key['id'] or flow['phase']=='open'):
                    cases.append(dict(id=c['id'], version=c['version'], due=c['due'], phase=flow['phase'],
                                      expired=now>=c['due'], path=c['path']))
            return dict(project=key['project'],executor=key['executor'],cases=cases)
        c,flow = project_case(db,key,body['id'])
        if action=='show':
            return card(c,flow)
        if action=='removed' and flow['phase']=='done':
            check(flow.get('client')==key['id'] and flow['response']==body,'回执与原确认不一致')
            return dict(id=c['id'],version=c['version'],phase='done',replayed=True)
        request_case(db,body)
    if action=='preflight':
        check(flow.get('client')==key['id'] and flow['phase']=='authorized' and
              type(body['target']) is type(flow['target']) and body['target']==flow['target'],
              '仅限领取人核验已授权的单项')
        item, = choices(flow)
        try:
            ctx = current_context(state)
            policy = verify_authority(ctx,c,flow,item)
            guard.live(item)
            now = int(time.time())
            check(now<flow['expires'], '授权已过期')
        except ERRORS as exc:
            # A failed execution check consumes the grant. A second try needs a fresh review.
            with registry(state,write=True) as db:
                c,flow = request_case(db,body)
                reason = str(exc)[:240] if type(exc) is ValueError else '无法确认占用、文件锁或节点状态'
                flow.update(phase='blocked',blocker=reason)
                save(db,c,flow,int(time.time()),'XDocker','执行前复查受阻，原授权失效 · '+reason)
            raise ValueError('已暂停并撤销单项授权，请重新复核') from None
    with registry(state,write=True) as db:
        current_projects, _ = access.catalog(state)
        key = access.authenticate(state,client,current_projects)
        c,flow = request_case(db,body)
        phase = flow['phase']
        check(key['stamp']==flow['stamp'] and key['project']==flow['project']
              and (action=='claim' or flow.get('client')==key['id']), '无权处理该复核单')
        check(action=='removed' or flow['issued']<=now<c['due'], '已过复查期，请管理员重新复核')
        if action=='claim':
            check(phase=='open', '复核单已被领取或已回复')
            flow.update(phase='claimed',executor=key['executor'],client=key['id'],manual=False)
            detail = '已领取，仅复核'
        elif action=='release':
            check(phase in ('claimed','authorized','prepared'), '当前不能交还复核单')
            for name in ('client','executor','target','expires','revision','policy','execution',
                         'prepared','identity','verdict','evidence','targets'):
                flow.pop(name,None)
            flow.update(phase='open')
            detail = '工具确认未执行，已交还复核单，原授权失效'
        elif action=='reply':
            check(phase=='claimed','请先领取复核单')
            detail = respond(flow, {k:body[k] for k in ('verdict','targets','evidence')})
        elif action=='preflight':
            now = int(time.time())
            check(now<flow['expires'],'授权已过期')
            revalidate(db,ctx,flow,item,policy)
            flow.update(phase='prepared',prepared=now,expires=min(now+PREPARED,flow['expires']),
                        execution=uuid.uuid4().hex,identity=item['signature'])
            detail = '执行前复查通过，待项目工具回执 · '+str(item['id'])
        elif action=='removed':
            check(phase=='prepared' and body['execution']==flow['execution'] and body['identity']==flow['identity']
                  and type(body['target']) is type(flow['target']) and body['target']==flow['target']
                  and valid(body['receipt']) and type(body['removed_at']) is int
                  and flow['prepared']<=body['removed_at']<flow['expires'] and body['removed_at']<=now,
                  '缺少匹配的执行核验、范围、时间或原工具回执')
            item, = choices(flow)
            check(not guard.registered(db,item['path']), '存在独立登记或版本引用')
            guard.absent(item)
            flow.update(phase='done',receipt=body['receipt'],completed=body['removed_at'],response=body)
            detail = '已核实原路径消失 · 单项 '+str(item['id'])+' · 回执 '+body['receipt']
            return save(db,c,flow,now,actor,detail,status='closed')
        else:
            raise ValueError('未知复核动作')
        result = save(db,c,flow,now,actor,detail)
        if action=='preflight':
            result.update(execution=flow['execution'],target=flow['target'],identity=flow['identity'],
                          expires=flow['expires'],path=item['path'],stat=[str(v) for v in item['stat']])
        return result
