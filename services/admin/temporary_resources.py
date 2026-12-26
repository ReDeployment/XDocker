"""Cached inventory, serialized collection and ID-only, non-destructive previews."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from flask import jsonify, request
from host_metrics import atomic_json, read_json
from project_identity import identities
from workstation import database, enabled
from workstation_paths import layout, load, lock
from resource_leases import ledger_view, task_coverage
import retention
import project_review
import temporary_tracking as tracking
import directory_rules

INTERVAL = 6 * 3600
RETRY = 900
QUEUE_WAIT = 120
INSPECTION_WAIT = 900
SCAN_TIMEOUT = 600
SCAN_INTERVAL = 60
ROUTE = '/api/resources/temporary'
REPO = Path(__file__).resolve().parents[2]


def read(path):
    try:
        return read_json(path)
    except FileNotFoundError:
        return {}


@contextmanager
def control(root):
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        info = read(root/'temporary-state.json')
        yield info
        atomic_json(root/'temporary-state.json', info)
    finally:
        os.close(fd)


def active(info, now):
    wait = INSPECTION_WAIT if info.get('inspecting') else QUEUE_WAIT
    return bool(info.get('started') and now-info['started'] < wait+SCAN_TIMEOUT+180)


def due(info, now):
    return (info.get('requested') or now >= info.get('next', 0) or
            0 < info.get('inspectionRetry', 0) <= now)


def scan_wait(info, now):
    records = info.get('records')
    return max(0, records[0]['at']+SCAN_INTERVAL-now) if records else 0


def progress(root, info):
    """Read only the current collector's admission state. Never persist it or report other jobs."""
    if not info.get('started'):
        return {}
    try:
        with database(root) as db:
            job = db.execute(
                """SELECT status,reason FROM jobs
                   WHERE project='XDocker' AND source='inventory' AND kind='build'
                   AND status IN ('waiting','running') AND created>=?
                   ORDER BY rowid DESC LIMIT 1""", (info['started'],)).fetchone()
            if job:
                return dict(phase=job['status'], reason=job['reason'])
    except (RuntimeError, OSError, sqlite3.Error):
        pass
    return {}


def schedule(root, docker, stopping, operations=False):
    """Use the same host admission control as builds and backups. Never run in a web request."""
    with control(root) as info:
        now = int(time.time())
        if active(info, now) or not due(info, now):
            return
        scheduled = info.get('next',0)
        retry = bool(info.pop('inspectionRetry', 0) and not info.get('requested') and now < scheduled)
        inspection = bool(info.pop('inspection', False) and info.get('requested')) or retry
        info.update(started=now, inspecting=inspection, requested=False, error='')
    wait = INSPECTION_WAIT if inspection else QUEUE_WAIT
    env = os.environ.copy()
    env.setdefault('XDG_RUNTIME_DIR', '/run/user/'+str(os.getuid()))
    cmd = [sys.executable, '-IB', str(REPO/'scripts/workstation-run.py'), '--state', str(root),
           '--project', 'XDocker', '--kind', 'build', '--source', 'inventory', '--wait', str(wait),
           '--', 'ionice', '-c', '3', sys.executable, '-IB', str(REPO/'services/admin/temporary_scan.py'),
           str(root), 'docker' if docker else 'native']
    if inspection:
        cmd.append('--inspect')
    elif operations:
        cmd.append('--operations')
    code = 125
    try:
        with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL) as child:
            while child.poll() is None:
                if stopping.wait(1) or time.time()-now > wait+SCAN_TIMEOUT:
                    child.terminate()
                    break
            code = child.wait()
    finally:
        message = {0: '', 124: '等待调度超时，稍后重试'}.get(code, '盘点未完成，请检查采集服务日志')
        with control(root) as info:
            at = int(time.time())
            # On-demand diagnostics never execute or postpone planned reclamation.
            planned = max(at+60, scheduled) if inspection and scheduled else at+(RETRY if code else INTERVAL)
            if inspection and code == 124:
                message = '体检排队超时，可稍后重新申请'
                if not retry and not info.get('requested') and at+RETRY < planned:
                    info['inspectionRetry'] = at+RETRY
                    message = '体检排队超时，已安排一次仅体检重试'
            records = [dict(start=now, at=at, error=message, inspection=inspection)] + info.get('records', [])
            info.update(started=0, inspecting=False, error=message, records=records[:30], next=planned)


def watch(root, stopping, docker, operations=False):
    while not stopping.is_set():
        try:
            if enabled(root) and (root/'usage.sqlite3').is_file() and not (root.parent/'updates/maintenance').exists():
                info = read(root/'temporary-state.json')
                if due(info, time.time()):
                    schedule(root, docker, stopping, operations)
        except Exception as exc:
            print('XD_TEMPORARY_SCAN_FAILED', type(exc).__name__, file=sys.stderr, flush=True)
        stopping.wait(10)


def grouped(rows, index, data=Path('/data')):
    """Use confirmed identities only. A similar directory basename is not proof of ownership."""
    org = index.get('org', {})
    names = index['names']
    by_dir = {Path(path): owners for path, owners in index['directories'].items()}
    owners = {}
    workspace_names = {g['name'].casefold(): key for key, g in org.get('groups', {}).items()
                       if g['name'].endswith('Workspace')}
    scopes = {}
    env = layout(data)
    def scope(p):
        if env.scope(p) not in ('runtime','workspace','worktrees') or '..' in p.parts:
            return None
        parts = env.relative(p).parts
        n = 3 if parts[:2] == ('workspace','X') else 2
        return parts[:n] if len(parts) >= n else None
    for path, projects in by_dir.items():
        if scope(path):
            scopes.setdefault(scope(path), set()).update(org.get('members', {}).get(k) for k in projects)
    for row in rows:
        p = Path(row['path'])
        raw = (row['job'] or {}).get('project', '')
        projects = next((by_dir[q] for q in (p, *p.parents) if q in by_dir), [])
        project = index['links'].get(raw, raw) if raw else (
            projects[0] if len(projects) == 1 else owners.get(row['parent'], '') if not projects else '')
        owners[row['id']] = project
        group = org.get('members', {}).get(project, '_none')
        inferred = False
        area = scope(p)
        if group == '_none' and not project and area and not projects:
            # Attribute the workspace only. Never manufacture a project or job ID.
            name = area[-1].casefold()
            matches = scopes.get(area, set())
            if len(matches) == 1 and None not in matches:
                group = next(iter(matches))
            else:
                # A shared service directory can include an ungrouped entry. Only infer a
                # workspace when its exact name agrees with all other registered groups.
                candidate = workspace_names.get(name, workspace_names.get(name+'workspace', '_none'))
                if not matches-{None,candidate}:
                    group = candidate
            inferred = group != '_none'
        elif not project and projects:
            matches = {org.get('members', {}).get(k) for k in projects}
            if len(matches)==1 and None not in matches:
                group, inferred = next(iter(matches)), True
        row.update(project=project, name=names.get(project, project), group=group, inferred=inferred,
                   workspace=org.get('groups', {}).get(group, {}).get('name', '未分组'))


def review_clues(rows, index, projects, directory):
    """Read-only routing hints. No change to a job, owner, registry or authorization check."""
    env = layout(directory.get('root','/data'), directory.get('paths'))
    active = {p['id']:p for p in projects or []}
    org = index.get('org',{})
    by_group, labels = {}, {}
    for key,p in active.items():
        if p['group']!='_none':
            by_group.setdefault(p['group'],set()).add(key)
    for label, key in index['links'].items():
        if key in active:
            labels.setdefault(label.casefold(),set()).add(key)
    roots = {}
    for folder, owners in index['directories'].items():
        path = Path(folder)
        # A former home/workspace spelling is a possible match, never a confirmed symlink.
        if env.workspace == Path('/data/workspace') and path.parts[1:2]==('home',) and path.parts[3:4]==('workspace',):
            path = Path('/data',*path.parts[3:])
        roots.setdefault(path,set()).update(owners)
    hints = {i['item']:i['hint'] for i in (directory.get('report') or {}).get('items',[])
             if directory.get('current') and i.get('item') and i.get('hint') and i['hint'].get('project') in active}
    routes = {}
    for row in rows:
        path = Path(row['path'])
        owner = row['project']
        hint = hints.get(row['id'])
        parent = routes.get(row['parent'])
        possible = next((roots[p] for p in (path,*path.parents) if p in roots),set())
        parts = env.relative(path).parts if env.scope(path) in ('runtime','worktrees') else ()
        scope = parts[1] if len(parts)>1 else ''
        direct = labels.get(scope.casefold(),set()) if scope and not scope.startswith('home-build-') else set()
        if owner:
            keys = {owner} & active.keys()
            via = ('job' if row.get('job') else 'registered') if keys else 'unregistered'
            if row.get('job') and owner in active:
                actual = next((index['directories'][str(p)] for p in (path,*path.parents)
                               if str(p) in index['directories']),[])
                if actual and owner not in actual:
                    keys,via = {owner,*actual} & active.keys(),'conflict'
        elif possible:
            keys, via = possible & active.keys(), 'shared'
        elif hint:
            keys, via = {hint['project']}, hint['via']
        elif parent and parent['candidates']:
            keys, via = set(parent['candidates']), 'parent'
        elif direct:
            keys, via = direct, 'name'
        else:
            keys, via = by_group.get(row.get('group'),set()), 'group'
        if not keys and via not in ('unregistered','conflict'):
            via = 'none'
        if not owner and row['group']=='_none' and keys:
            common = {active[k]['group'] for k in keys}
            if len(common)==1 and '_none' not in common:
                group = next(iter(common))
                row.update(group=group,inferred=True,workspace=org.get('groups',{}).get(group,{}).get('name','未分组'))
        status = ('blocked' if via in ('conflict','unregistered') else 'assigned' if owner else
                  'missing' if not keys else 'suggested' if len(keys)==1 else 'multiple')
        row['routing'] = routes[row['id']] = dict(via=via, status=status, candidates=sorted(keys)[:32], total=len(keys))
        if row.get('decision')=='review':
            if row.get('projectReview'):
                row.update(decision='waiting',step='已发起项目复核，请查看原单')
            elif status=='blocked':
                row.update(decision='unknown',step='先核对任务和项目登记，修正后重新体检')


def preview(data, selected):
    from temporary_scan import directory, fingerprint
    rows = {row['id']: row for row in data['rows']}
    if (not isinstance(selected, list) or not 1 <= len(selected) <= 100 or
            any(not isinstance(k, str) or k not in rows for k in selected) or len(set(selected)) != len(selected)):
        raise ValueError('请选择 1 至 100 个不同的盘点项')
    result = []
    total = 0
    for key in selected:
        row = rows[key]
        parent = row['parent']
        overlap = False
        while parent:
            if parent in selected:
                overlap = True
                break
            parent = rows[parent]['parent']
        try:
            with directory(Path(row['path'])) as fd:
                changed = fingerprint(os.fstat(fd)) != row['identity']
        except (OSError, ValueError):
            changed = True
        risks = ['目录已变化或无法访问，请重新盘点'] if changed else row['risks']
        if not overlap:
            total += row['size']
        result.append(dict(id=key, overlap=overlap, risks=risks, changed=changed,
                           eligible=bool(not changed and row.get('eligible')), next=row.get('next','verify'),
                           status='hold' if changed else row['status']))
    return dict(items=result, size=total, revision=data['revision'])


def after_action(result, action, root, audit):
    if result.get('queued'):
        with control(root) as info:
            info.update(requested=int(time.time()), inspection=False)
    audit('temporary.'+action,'workstation','处理 '+str(result.get('count',1))+' 项')
    return jsonify(result), 202 if result.get('queued') else 200


def register_temporary(app, state, audit):
    root = Path(state)/'workstation'

    @app.get(ROUTE+'/reports')
    def directory_snapshot():
        if not app.config.get('NATIVE_MODE') or not enabled(root):
            return jsonify(enabled=False)
        if not request.args:
            # A visible report may check freshness without reading the inventory, triggering
            # collection or resetting the operator's forms and scroll position.
            try:
                status = read(root/'temporary-state.json')
                records = directory_rules.index(root)
                changes = tracking.summary(root)
                return jsonify(revision=records[0]['revision'] if records else None,
                               busy=bool(status.get('started') or status.get('requested')),
                               scanWait=scan_wait(status,int(time.time())),
                               pending=changes.get('pending'), watching=changes['watch'].get('running'),
                               error=status.get('error'), inspectionRetry=status.get('inspectionRetry'),
                               **progress(root, status))
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                return jsonify(error='体检状态暂不可用，请刷新记录'), 503
        revision = request.args.get('revision', '')
        if set(request.args) != {'revision'} or not directory_rules.KEY.fullmatch(revision):
            return jsonify(error='请选择留存的体检报告'), 400
        try:
            records = directory_rules.index(root)
            if not any(row['revision'] == revision for row in records):
                return jsonify(error='该报告已轮换，请刷新记录'), 404
            return jsonify(report=directory_rules.snapshot(root, records, revision))
        except (OSError, ValueError, TypeError, KeyError):
            return jsonify(error='历史报告暂不可用，请刷新记录'), 503

    @app.get(ROUTE+'/history')
    def temporary_history():
        if not app.config.get('NATIVE_MODE') or not enabled(root):
            return jsonify(enabled=False)
        try:
            data = tracking.history(root,request.args)
            if any(item.get('file') for item in data['items']):
                if (root/tracking.STORE).exists():
                    with tracking.registry(root) as db:
                        config = retention.policy(db)
                else:
                    config = retention.DEFAULT
                tracking.explain_files(data,read(root/'temporary.json'),config)
            return jsonify(data)
        except ValueError:
            return jsonify(error='请检查追踪范围、筛选条件和页码'),400
        except (OSError,sqlite3.Error,TypeError):
            return jsonify(error='文件追踪暂不可用，请稍后重试'),503

    @app.route(ROUTE, methods=['GET', 'POST'])
    def temporary_status():
        if request.method == 'POST' and app.config.get('NATIVE_MODE') and enabled(root):
            with lock(root,exclusive=False):
                return temporary_response()
        return temporary_response()

    def temporary_response():
        if not app.config.get('NATIVE_MODE') or not enabled(root):
            if request.method == 'GET':
                return jsonify(enabled=False)
            return jsonify(error='本机未启用工作站'), 409
        writable = app.config.get('NATIVE_OPERATIONS_ENABLED', False)
        try:
            status = read(root/'temporary-state.json')
            env = load(root)
            report = read(root/'temporary.json')
            stale = bool(report) and report.get('environmentRevision',0) != env.revision
            now = int(time.time())
            if request.method == 'POST':
                body = request.get_json()
                if not isinstance(body, dict):
                    return jsonify(error='请求格式无效'), 400
                if body in ({'action': 'scan'}, {'action': 'directory-scan'}):
                    if not writable:
                        return jsonify(error='当前实例无权请求重新盘点'), 403
                    with control(root) as info:
                        if info.get('requested') or active(info, now):
                            return jsonify(error='已有待执行的盘点'), 409
                        wait = scan_wait(info,now)
                        if wait:
                            return jsonify(error=f'刚完成盘点，请在 {wait} 秒后再申请。'), 409
                        inspection = body['action'] == 'directory-scan'
                        info.update(requested=now, inspection=inspection)
                    audit('temporary.'+body['action'], 'workstation', '请求目录体检' if inspection else '请求盘点')
                    return jsonify(queued=True), 202
                if stale:
                    return jsonify(error='工作环境已变更，请重新盘点'),409
                action = body.get('action')
                fields = {'preview': {'action','revision','ids'},
                          'decide': {'action','revision','ids','token','decision','owner','reason','days'},
                          'policy': {'action','previous','values'}, 'case': {'action','operation','id','version'}}
                fields['review-action'] = {'action','id','version','operation','data'}
                fields['directory-policy'] = {'action','previous','scopes','checks'}
                fields['directory-revoke'] = {'action','previous','key'}
                fields['directory-except'] = {'action','previous','key','revision','project','owner','reason','days'}
                fields['review-open'] = fields['file-review-open'] = {
                    'action','revision','ids','token','project','confirmed','owner','reason','days'}
                fields.update({'file-preview':fields['preview'],'file-decide':fields['decide']})
                if not isinstance(action,str) or set(body) != fields.get(action):
                    return jsonify(error='不支持的处理方式或字段'), 400
                if action not in ('preview','file-preview') and not writable:
                    return jsonify(error='当前实例是只读模式'), 403
                try:
                    if action.startswith('directory-'):
                        with control(root) as info:
                            if active(info, now):
                                return jsonify(error='正在体检，请在完成后核对新结果再保存'), 409
                            try:
                                version = directory_rules.change(root,body,now)
                            except OSError:
                                return jsonify(error='目录或规则文件不可用，请重新体检后核对'), 409
                            if not info.get('requested'):
                                info.update(requested=now, inspection=True)
                        audit('temporary.'+action, 'workstation', '目录规范已更新至第 '+str(version)+' 版')
                        return jsonify(queued=True, version=version), 202
                    if action=='policy':
                        policy = retention.change_policy(root,body['previous'],body['values'])
                        return after_action(dict(policy=policy),action,root,audit)
                    if action=='review-action':
                        result = project_review.admin(root,body,now)
                        return after_action(result,action,root,audit)
                    if action=='case':
                        snapshot = read(root/'temporary.json') if body['operation']=='purge' else None
                        return after_action(retention.case_action(root,body,now,snapshot),action,root,audit)
                except ValueError as exc:
                    return jsonify(error=str(exc)),409
            if stale:
                report = {}
            items = report.get('rows', [])
            if request.method == 'POST' and (
                    not report or body['revision'] != report['revision'] or not 0 <= now-report['at'] <= INTERVAL+RETRY):
                return jsonify(error='盘点已更新或过期，请刷新或重新盘点后再选'), 409
            try:
                leases = ledger_view(root, items, now)
                tracking.protect_changes(root,report)
                reviews = retention.history(root,report,now)
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                if request.method == 'POST':
                    return jsonify(error='无法核实资源登记，暂不提供预览'), 503
                reviews = None
                leases = dict(at=now, entries=[], error='资源登记暂不可用，所有目录暂时保留')
                for item in items:
                    item.update(status='hold', risks=['资源登记不可读']+item['risks'])
            if request.method == 'POST':
                try:
                    snapshot = report
                    files = action in ('file-preview','file-decide','file-review-open')
                    if files:
                        report,result = tracking.file_preview(root,report,reviews,body['ids'])
                        if action=='file-decide' and body['decision'] not in ('retain','project'):
                            return jsonify(error='历史文件只允许登记复核或保留'),409
                    else:
                        result = preview(report,body['ids'])
                    if action in ('preview','file-preview'):
                        if writable:
                            retention.proposal(root,report,result,reviews['policy'],now)
                        return jsonify(result)
                    with control(root):
                        if read(root/'temporary.json').get('revision') != report['revision']:
                            return jsonify(error='已重新盘点，请重新预览'),409
                        if not files:
                            grouped(items,identities(app),env)
                        if action in ('review-open','file-review-open'):
                            done = project_review.assign(root,snapshot,report,result,reviews,body,now)
                        else:
                            done = retention.decide(root,report,result,reviews['policy'],body,now)
                    return after_action(done,body.get('decision',action),root,audit)
                except ValueError as exc:
                    return jsonify(error=str(exc)), 400 if action in ('preview','file-preview') else 409
                except OSError:
                    return jsonify(error='原路径已变化或无法核对，请重新盘点'),409
            index = identities(app)
            grouped(items, index, env)
            warnings = list(report.get('warnings', []))
            if reviews is not None:
                try:
                    project_review.display(root,report,reviews,now)
                except project_review.ERRORS:
                    reviews['projects'] = None
                    warnings.append('项目复核信息暂不可用，请刷新后核对项目登记和复核凭据')
            fresh = bool(report and 0<=now-report.get('at',0)<=INTERVAL+RETRY)
            if not fresh:
                for item in items:
                    item['eligible'] = False
            tracking.advise(report,now,fresh and reviews is not None)
            try:
                tracked = tracking.summary(root, report)
            except tracking.ERRORS:
                tracked = dict(ready=False,watch={})
                warnings.append('历史追踪索引暂不可用，请检查节点权限和容量')
            if tracked.get('ready') and not tracked.get('watch',{}).get('running'):
                warnings.append('实时追踪未运行，请检查采集服务，仍可查询历史')
            if (tracked.get('watch',{}).get('gaps') or report.get('tracking',{}).get('gaps') or
                    (tracked.get('watch',{}).get('lost') or 0)>(tracked.get('scan') or 0) or
                    (tracked.get('limited') or 0)>(tracked.get('scan') or 0)):
                warnings.append('部分事件或文件明细不完整，见「文件追踪」')
            if leases.get('error'):
                warnings.append(leases['error'])
            elif any(e['outcome'] == 'uncertain' for e in leases['entries']):
                warnings.append('部分资源续租中断，请在「资源登记」核实使用者')
            if any('扫描不完整' in row['risks'] for row in items):
                warnings.append('部分目录扫描不完整，占用仅供参考')
            if report.get('directoryCheck'):
                report['directoryCheck'].pop('settled',None)
                for entry in report['directoryCheck'].get('items',[]):
                    entry.pop('signature',None)
            if reviews and any(c['status']=='uncertain' for c in reviews['cases']):
                warnings.append('回收中断或结果不明，请检查处理记录')
            if any(c.get('issue') for c in leases.get('lifecycle',{}).get('clients',[])):
                warnings.append('部分版本核验失败，保留原记录')
            if index.get('unavailable'):
                warnings.append('项目登记暂不可用')
            if report and now-report['at'] > INTERVAL+RETRY:
                warnings.append('盘点已过期，需重新盘点后预览')
            if status.get('error') and not status.get('requested'):
                warnings.append(status['error'])
            if (status.get('requested') and now-status['requested'] > 90) or (
                    status.get('started') and not active(status, now)):
                warnings.append('采集进程未响应，请检查原生控制台的 --collect 设置')
            status.update(progress(root, status))
            status['scanWait'] = scan_wait(status, int(time.time()))
            try:
                coverage = None if leases.get('error') else task_coverage(root, now)
            except (OSError, sqlite3.Error, ValueError, RuntimeError):
                coverage = None
            try:
                directory = directory_rules.view(root, report)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                directory = dict(error='目录体检报告暂不可用，请检查规则和报告存储后重试')
            if reviews and reviews.get('projects') is not None:
                review_clues(items, index, reviews['projects'], directory)
            return jsonify(enabled=True, writable=writable, report=report, status=status, coverage=coverage, tracking=tracked,
                           directory=directory,
                           warnings=warnings, interval=INTERVAL, leases=leases, reviews=reviews)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            return jsonify(error='无法读取盘点记录，请检查状态目录和权限'), 503
