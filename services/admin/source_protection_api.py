"""Read summaries only. Admin can request a known pair, never a path or restic command."""
import os
from pathlib import Path
import re
import time
import fcntl
from flask import jsonify, request
from host_metrics import read_json, atomic_json


def register_source_protection(app, state, audit):
    base=Path(state)/'source-protection'

    def current():
        if not app.config.get('NATIVE_MODE') or not base.exists():
            return None
        if base.resolve()!=base or base.stat().st_mode & 0o077:
            raise ValueError('unsafe')
        if not (base/'report.json').exists():
            return None
        return read_json(base/'report.json', 16*1024*1024)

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
            return jsonify(connected=True, writable=writable(report), pending=(base/'request.json').exists(),
                           projects=report['projects'], missing=report.get('missing',[]),
                           scanned=report.get('scanned'), heartbeat=report['heartbeat'], enabled=report['enabled'],
                           running=report.get('running'),errors=report['errors'],
                           latest=latest,history=[public_record(r) for r in history],
                           drills=report['drills'])
        except (ValueError, KeyError, TypeError, OSError):
            return jsonify(error='无法读取源码备份记录，请检查采集结果和权限。'),503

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
