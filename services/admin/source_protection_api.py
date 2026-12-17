"""Read summaries only. Admin can request a known pair, never a path or restic command."""
import os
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

    @app.get('/api/source-protection')
    def protection_list():
        try:
            report=current()
            if report is None:
                return jsonify(connected=False)
            history=report['history']
            latest=report['latest']
            config=base/'settings.json'
            settings=checked_settings(read_json(config)) if config.exists() else DEFAULTS
            return jsonify(connected=True,settings=settings,preview=preview(history,settings,report['drills']), writable=writable(report), pending=(base/'request.json').exists(),
                           events=report.get('events',[]), deferred=report.get('deferred'),
                           projects=report['projects'], missing=report.get('missing',[]),
                           scanned=report.get('scanned'), heartbeat=report['heartbeat'], enabled=report['enabled'],
                           running=report.get('running'),errors=report['errors'],
                           latest=latest,history=[public_record(r) for r in history],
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
