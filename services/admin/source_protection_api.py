"""Read summaries only. Admin can request a known pair, never a path or restic command."""
import uuid
import hashlib
import json
import source_scope as scope
from pathlib import Path
import re
import time
import datetime
import fcntl
from flask import jsonify, request
from host_metrics import read_json, atomic_json


DEFAULTS = dict(hourly=True, daily=True, daily_hour=4, monthly=True,
                hours=24, days=30, weeks=12, months=12)


def checked_settings(data):
    if not isinstance(data,dict) or set(data)!=set(DEFAULTS):
        raise ValueError('settings')
    for key,value in data.items():
        if type(value) is not type(DEFAULTS[key]):
            raise ValueError('invalid-type')
        if type(value) is int and not ((0<=value<=23) if key=='daily_hour' else (1<=value<=365)):
            raise ValueError('range')
    return data


def preview(records,settings,drills=None):
    # Display-only. Keep any version outside the visible window untouched.
    result={}
    tz=datetime.timezone(datetime.timedelta(hours=8))
    for disk in ('backup1','backup2'):
        groups=[('days','%Y-%m-%d'),('weeks','%G-%V'),('months','%Y-%m')]
        if disk=='backup1':
            groups.insert(0,('hours','%Y-%m-%d-%H'))
        rows=[r for r in records if r['disk']==disk]
        kept=set()
        for key,fmt in groups:
            buckets=set()
            for r in rows:
                bucket=datetime.datetime.fromtimestamp(r['finished'],tz).strftime(fmt)
                if bucket not in buckets and len(buckets)<settings[key]:
                    buckets.add(bucket)
                    kept.add(r['snapshots']['source'])
        # Always retain a known good restore and the last copy of each directory.
        if drills is not None:
            protected=set()
            for r in rows:
                paths=set(r.get('paths',[]))
                if paths-protected:
                    kept.add(r['snapshots']['source'])
                protected.update(paths)
            for verified in drills:
                if verified['disk']==disk:
                    kept.add(verified['snapshots']['source'])
        candidates=[r['snapshots']['source'] for r in rows if r['snapshots']['source'] not in kept]
        result[disk]=dict(kept=len(rows)-len(candidates),review=len(candidates))
        if drills is not None:
            result[disk]['candidates']=candidates
    return result


def register_source_protection(app, state, audit):
    base=Path(state)/'source-protection'

    def current():
        if not app.config.get('NATIVE_MODE') or not base.exists():
            return None
        if base.resolve()!=base or base.stat().st_mode & 0o077:
            raise ValueError('unsafe')
        if not (base/'report.json').exists():
            return None
        return read_json(base/'report.json', 32*1024*1024)

    def writable(report):
        return bool(report and report.get('enabled') and app.config.get('NATIVE_OPERATIONS_ENABLED')
                    and not report.get('running') and 0<=time.time()-report['heartbeat']<900)

    def public_record(row):
        return {k:row[k] for k in ('disk','at','finished','free','count','snapshots','status','paths') if k in row}

    def rules():
        f = base/'scope.json'
        return scope.checked(read_json(f)) if f.exists() or f.is_symlink() else scope.EMPTY

    def project_rows(report, config):
        overrides = config.get('estimates', {}) if config.get('catalog') == report.get('catalog') else {}
        for item in report['projects']:
            path = item['dir']
            rule = scope.effective_policy(item, config)
            totals = overrides.get(path, item.get('totals'))
            if totals and rule['mode'] == 'default_off':
                totals = scope.inactive_totals(totals)
            yield dict(item, category=scope.classification(item), policy=rule,
                       version=(totals or {}).get('version',''), totals=totals)

    def business():
        try:
            data = read_json(base/'business-inventory.json')
            keys = ('name','kind','state','evidence','at','storage')
            return dict(checked=data['checked'], rows=[{k:row.get(k) for k in keys} for row in data['rows']])
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            return None

    def batch_scope(body, save, old, rows, catalog):
        # Indices are bound to this exact ordered scan. Even long paths fit the POST limit.
        indices = body['indices']
        action = body['operation']
        if (action not in ('paused', 'excluded', 'resume') or not isinstance(indices, list)
                or not 1 <= len(indices) <= len(rows)
                or any(type(i) is not int or i < 0 or i >= len(rows) for i in indices)
                or len(set(indices)) != len(indices) or 'path' in body or 'policy' in body):
            return jsonify(error='请重新选择有效目录及批量操作。'),400
        ordered = list(rows)
        new = dict(old, projects=dict(old['projects']), catalog=catalog['id'],
                   resume=dict(old.get('resume', {})))
        estimates = {p:r['totals'] for p,r in rows.items()}
        changes, blocked = [], []
        for index in indices:
            path = ordered[index]
            row = rows[path]
            previous = row['policy']
            mode = previous['mode']
            if action == 'resume':
                if mode not in scope.OFF:
                    continue
                mode = new['resume'].pop(path, 'only' if previous['include'] else 'auto')
            else:
                if mode == action or (mode in ('excluded', 'default_off') and action == 'paused'):
                    continue
                if mode not in scope.OFF:
                    new['resume'][path] = mode
                mode = action
            local = scope.validate(dict(previous, mode=mode))
            after = scope.evaluate(catalog['items'][path], local, new['exclude'])
            if mode not in scope.OFF and not after['count']:
                blocked.append(path)
            risk = mode in scope.OFF and previous['mode'] not in scope.OFF and bool(
                row.get('changed') or row.get('ahead') or not row.get('remote') or row.get('incomplete'))
            changes.append(dict(index=index, mode=mode, risk=risk, count=after['count'], size=after['size']))
            estimates[path] = after
            new['projects'][path] = local
        if not any(t['count'] for t in estimates.values()):
            blocked.append('至少保留一个有效目录')
        key = hashlib.sha256(json.dumps([catalog['id'],old['revision'],action,indices,changes]).encode()).hexdigest()
        if not save:
            return jsonify(changes=changes,blocked=blocked,preview=key)
        if not changes or blocked:
            return jsonify(error='没有可提交的变更，或保护范围将被清空。'),400
        if body.get('preview') != key or (any(c['risk'] for c in changes) and body.get('reviewed') is not True):
            return jsonify(error='请重新预览并确认需要留意的目录。'),409
        new.update(revision=uuid.uuid4().hex, estimates=estimates)
        atomic_json(base/'scope.json', new)
        audit('source-scope-batch', '\n'.join(ordered[c['index']] for c in changes), action)
        return jsonify(saved=True, revision=new['revision'], count=len(changes))

    def scope_request(body, save):
        report = current()
        if not report or not report.get('catalog') or (save and not writable(report)):
            return jsonify(error='盘点尚未完成或调度忙，请稍后刷新。'),409
        old = rules()
        if body.get('revision') != old['revision'] or body.get('catalog') != report['catalog']:
            return jsonify(error='保护规则或盘点已更新，请刷新后重新预览。'),409
        rows = {p['dir']:p for p in project_rows(report, old)}
        catalog = read_json(base/'catalog.json', 96*1024*1024)
        if catalog['id'] != report['catalog'] or set(catalog['items']) != set(rows):
            return jsonify(error='文件清单已更新，请刷新。'),409
        if 'indices' in body:
            return batch_scope(body, save, old, rows, catalog)
        path = body['path']
        if not isinstance(path,str) or (path and path not in rows):
            raise ValueError('unknown-path')
        # Default-off is derived, never written as an explicit permanent exclusion.
        inherit = bool(path and body['policy'] == scope.DEFAULT_OFF)
        if inherit:
            rule = scope.default_policy(rows[path])
            if rule != scope.DEFAULT_OFF:
                raise ValueError('invalid-category')
        else:
            rule = scope.validate(body['policy'], not path)
        new = dict(old, projects=dict(old['projects']), catalog=catalog['id'])
        if path:
            previous = rows[path]['policy']['mode']
            new['resume'] = dict(old.get('resume', {}))
            if inherit:
                new['resume'].pop(path, None)
                new['projects'].pop(path, None)
            else:
                if rule['mode'] not in scope.OFF:
                    new['resume'].pop(path, None)
                elif previous not in scope.OFF:
                    new['resume'][path] = previous
                new['projects'][path] = rule
        else:
            new['exclude'] = rule['exclude']
        estimates = {p:r['totals'] for p,r in rows.items()}
        page, query, kind, status = (body.get('page',0), body.get('query',''), body.get('kind',''), body.get('status',''))
        if (type(page) is not int or not 0<=page<=1000000 or not isinstance(query,str)
                or len(query)>240 or not isinstance(kind,str) or status not in ('','in','out')):
            raise ValueError('invalid-filter')
        found, samples, affected, blocked = 0, [], [], []
        query = query.casefold()

        def visit(name, size, category, why):
            nonlocal found
            if category=='private' or (kind and kind!=category) or query not in name.casefold():
                return
            if status and (status=='in') != (not why):
                return
            if page*30<=found<(page+1)*30:
                samples.append([name, size, category, why])
            found += 1

        for p in ([path] if path else rows):
            local = scope.effective_policy(rows[p], new)
            before = estimates[p]
            after = scope.evaluate(catalog['items'][p], local, new['exclude'], visit if path and not save else None)
            estimates[p] = after
            if after != before:
                affected.append([p,before['count'],after['count'],after['size']])
            if (not after['count'] and local['mode'] not in scope.OFF and
                    (before['count'] or (path and (local['mode']=='only' or after['skipped'])))):
                blocked.append(p)
        if not any(t['count'] for t in estimates.values()):
            blocked.append('至少保留一个有效目录')
        if not save:
            return jsonify(totals=estimates.get(path), files=samples, found=found, affected=affected,
                           blocked=blocked, before=rows[path]['totals'] if path else None)
        if blocked:
            return jsonify(error='规则将清空有效目录，请调整匹配规则或明确暂停该目录。'),400
        new.update(revision=uuid.uuid4().hex, estimates=estimates)
        atomic_json(base/'scope.json', new)
        audit('source-scope', path or 'global', rule.get('mode','exclude'))
        return jsonify(saved=True, revision=new['revision'])

    @app.post('/api/source-protection/scope-preview')
    def preview_scope():
        try:
            body = request.get_json()
            if isinstance(body,dict):
                return scope_request(body,False)
        except (ValueError, TypeError, KeyError, OSError):
            pass
        return jsonify(error='请检查清单与相对路径规则。仅选文件需填写匹配项。'),400

    @app.post('/api/source-protection/scope')
    def save_scope():
        try:
            body = request.get_json()
            if not isinstance(body,dict) or body.get('confirmation')!='确认保存':
                return jsonify(error='请确认保护范围。'),400
            if current():
                with (base/'runner.lock').open('a') as fd:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    return scope_request(body,True)
        except BlockingIOError:
            return jsonify(error='备份任务正在执行，请稍后重试。'),409
        except (ValueError, TypeError, KeyError, OSError):
            pass
        return jsonify(error='无法保存，请检查范围与文件清单。'),400

    @app.get('/api/source-protection')
    def protection_list():
        try:
            report=current()
            if report is None:
                return jsonify(connected=False)
            config_scope=rules()
            history=report['history']
            latest=report['latest']
            config=base/'settings.json'
            settings=checked_settings(read_json(config)) if config.exists() else DEFAULTS
            from project_identity import identities
            index = identities(app, resolve_paths=True)
            projects = list(project_rows(report,config_scope))
            for row in projects:
                owners = index['directories'].get(row['dir'], [])
                if owners:
                    row['registered_projects'] = [{'id': k, 'name': index['names'][k]} for k in owners]
            return jsonify(connected=True,org=index.get('org'),settings=settings,preview=preview(history,settings,report['drills']), writable=writable(report), pending=(base/'request.json').exists(),
                           events=report.get('events',[]), deferred=report.get('deferred'),
                           projects=projects, business=business(),
                           revision=config_scope['revision'], exclusions=config_scope['exclude'],
                           catalog=report.get('catalog'), missing=report.get('missing',[]),
                           scanned=report.get('scanned'), heartbeat=report['heartbeat'], enabled=report['enabled'],
                           running=report.get('running'),errors=report['errors'],
                           latest=latest,history=[public_record(r) for r in history],
                           temporary=[{k:r[k] for k in ('id','kind','disk','at','status','size','released',
                                      'due','retry','name') if k in r} for r in report.get('temporary',[])],
                           drills=report['drills'])
        except (ValueError, KeyError, TypeError, OSError):
            return jsonify(error='无法读取源码备份记录，请检查采集结果和权限。'),503

    @app.post('/api/source-protection/settings')
    def protection_settings():
        try:
            body=request.get_json()
            if not isinstance(body,dict) or set(body)!={'settings','previous','confirmation'} or body['confirmation']!='保存计划':
                return jsonify(error='请确认保存计划。'),400
            new=checked_settings(body['settings'])
            if not writable(current()):
                return jsonify(error='请在调度空闲时修改计划。'),409
            with (base/'runner.lock').open('a') as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                config=base/'settings.json'
                old=read_json(config) if config.exists() else DEFAULTS
                if old!=body['previous'] or not writable(current()):
                    return jsonify(error='计划已变更，请刷新核对。'),409
                atomic_json(config,new)
            audit('source-schedule','home','saved')
            return jsonify(saved=True)
        except (ValueError,TypeError,OSError,KeyError):
            return jsonify(error='设置无效或任务正在执行。'),409

    @app.post('/api/source-protection/release')
    def release_temporary_copy():
        body=request.get_json()
        if (not isinstance(body,dict) or set(body)!={'id','confirmation'}
                or not isinstance(body['id'],str) or not re.fullmatch('[0-9a-f]{32}',body['id'])
                or body['confirmation']!=body['id'][:12]):
            return jsonify(error='请核对恢复副本编号。'),400
        try:
            with (base/'runner.lock').open('a') as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                report=current()
                if not writable(report):
                    return jsonify(error='当前未开放回收，或有任务正在执行。'),409
                item=next((r for r in report.get('temporary',[]) if r['id']==body['id']),None)
                if not item or item['kind']!='manual' or item['status'] not in ('kept','manual_failed'):
                    return jsonify(error='恢复副本状态已变更，请刷新后核对。'),409
                item['status']='queued'
                atomic_json(base/'report.json',report)
            audit('source-release',body['id'][:12],'queued')
            return jsonify(queued=True),202
        except (ValueError,TypeError,KeyError,OSError):
            return jsonify(error='回收请求未登记，请检查任务状态。'),409

    @app.post('/api/source-protection/restore')
    def protection_restore():
        body=request.get_json()
        if (not isinstance(body,dict) or set(body)!={'snapshot','confirmation'}
                or not isinstance(body['snapshot'],str)
                or not re.fullmatch('[a-f0-9]{64}',body['snapshot'])
                or body['confirmation']!=body['snapshot'][:12]):
            return jsonify(error='请核对快照编号。'),400
        try:
            if not writable(current()):
                return jsonify(error='当前未开放隔离恢复，或任务正在执行。'),409
            with (base/'runner.lock').open('a') as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                report=current()
                if not writable(report) or (base/'request.json').exists():
                    return jsonify(error='已有任务等待处理。'),409
                pair=next((r for r in report['history'] if r['snapshots']['source']==body['snapshot']),None)
                if not pair or pair['status']!='complete':
                    return jsonify(error='找不到完整快照。'),404
                atomic_json(base/'request.json',dict(snapshot=body['snapshot'],requested=int(time.time())))
            audit('source-restore',body['snapshot'][:12],'queued')
            return jsonify(queued=True),202
        except (ValueError, KeyError, OSError):
            return jsonify(error='无法登记请求，请检查任务状态。'),409
