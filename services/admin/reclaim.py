"""Opt-in node-owned scratch only. Never rename or remove project workspaces or artifacts."""
from contextlib import contextmanager
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
import uuid

from artifact_registry import absent, decode, digest, encode, valid
from build_config import private
from resource_leases import STORE, check, current_job, ensure_identity, register, registry
import retention
from temporary_scan import DAY, directory, fingerprint, references
from process_occupancy import covered, matched

EXTENSIONS = {
    'scratch': {'.tmp','.log','.out','.trace'},
    'media': {'.png','.jpg','.jpeg','.webp','.webm','.mp4'},
    'report': {'.xml','.txt','.log','.json','.html'},
}
MARKER = '.home-task.json'
MAX_FILES = 1024
MAX_CASES = 10
LIMIT = 2*1024**3
FAILURES = (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error)


def allocate(state, base, category, tool, revision):
    """Only this constructor confers enrollment. A user-crafted receipt never does."""
    job = current_job(state)
    check(category in EXTENSIONS and valid(tool) and valid(revision,r'[0-9a-f]{7,64}'), '临时类型、工具号或摘要无效')
    private(base)
    parent = base.stat()
    path = Path(tempfile.mkdtemp(prefix='job.', dir=base))
    data = dict(manager='xdocker-resource/v1', project=job['project'], job_id=job['id'], uid=os.getuid(),
                path=str(path), purpose=category, tool_id=tool, revision=revision, created=int(time.time()))
    raw = encode(data).encode()
    with (path/MARKER).open('xb') as out:
        os.fchmod(out.fileno(),0o600)
        out.write(raw)
    (path/'tmp').mkdir(mode=0o700)
    rid = register(state,base,'job',path)
    with registry(state,write=True) as db:
        db.execute('INSERT INTO managed_scratch VALUES(?,?,?,?,?)',
                   (rid,category,digest(raw),parent.st_dev,parent.st_ino))
    return dict(version=1,action='allocate',job_id=job['id'],resource_id=rid,category=category,path=str(path/'tmp'))


def managed(db):
    if not retention.ready(db):
        return {}
    records = db.execute("""SELECT r.*,s.category,s.receipt,s.base_dev,s.base_ino,l.project,l.released,l.outcome,
                (SELECT count(*) FROM leases a WHERE a.resource=r.id AND a.released IS NULL) AS busy
                FROM managed_scratch s JOIN resources r ON s.resource=r.id
                JOIN leases l ON l.resource=r.id AND l.job=r.owner
                WHERE r.removed IS NULL AND r.kind='job'""")
    return {r['id']:dict(r) for r in records}


def fields(st):
    return [st.st_dev,st.st_ino,st.st_uid,st.st_mode,st.st_size,st.st_mtime_ns,st.st_ctime_ns]


def check_regular(st, root):
    check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
          and st.st_dev == root.st_dev and not st.st_mode & 0o7111, '非普通文件、链接、跨设备或可执行文件')


def mounted(path, refs, mounts):
    check(covered(refs, path),'超出进程占用核验范围')
    check(not matched(refs, path) and not any(p.is_relative_to(path) for p in mounts)
          and not any(p.is_relative_to(path) or (path.is_relative_to(p) and
                  kinds.intersection({'容器挂载','服务引用','外部软链'})) for p,kinds in refs.items()),
          '存在进程、挂载、服务或外部引用')


@contextmanager
def locked(base, path, item):
    """Pin the directory, marker and payload. A flat allowlist makes recursive deletion unnecessary."""
    private(base)
    check(path.parent == base and Path(item['path']).parent == base and
          valid(Path(item['path']).name,r'job\.[\w-]+') and
          (str(path)==item['path'] or valid(path.name,r'\.xdocker-isolated-[0-9a-f]{32}')), '路径不属于托管范围')
    with directory(base) as parent, directory(path) as fd:
        root = os.fstat(fd)
        ensure_identity(item,(root.st_dev,root.st_ino,root.st_uid))
        check((os.fstat(parent).st_dev,os.fstat(parent).st_ino)==(item['base_dev'],item['base_ino'])
              and not root.st_mode & 0o077 and root.st_dev == item['base_dev'], '托管根或目录权限变化')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        check(sorted(os.listdir(fd)) == [MARKER,'tmp'], '目录包含非托管内容')
        flags = os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW
        marker = os.open(MARKER,flags,dir_fd=fd)
        with os.fdopen(marker,'rb') as stream:
            st = os.fstat(marker)
            check_regular(st,root)
            fcntl.flock(marker,fcntl.LOCK_EX|fcntl.LOCK_NB)
            raw = stream.read(4097)
            check(not st.st_mode & 0o077 and len(raw)==st.st_size and len(raw)<=4096 and
                  digest(raw)==item['receipt'], '托管回执变化')
            data = decode(raw)
            check(data.get('manager')=='xdocker-resource/v1' and data['project']==item['project'] and
                  data['uid']==os.getuid() and data['job_id']==item['owner'] and data['path']==item['path']
                  and data['purpose']==item['category'] and data['tool_id']==item['tool']
                  and data['revision']==item['revision'], '托管归属不符')
            tmp = os.open('tmp',flags|os.O_DIRECTORY,dir_fd=fd)
            try:
                fcntl.flock(tmp,fcntl.LOCK_EX|fcntl.LOCK_NB)
                info = os.fstat(tmp)
                check(info.st_dev==root.st_dev and info.st_uid==os.getuid() and not info.st_mode & 0o077,
                      '临时子目录权限或设备变化')
                yield parent,fd,tmp,root,st
            finally:
                os.close(tmp)


def manifest(handles, item):
    parent,fd,tmp,root,marker = handles
    seen = {}
    total = 0
    with os.scandir(tmp) as entries:
        for e in entries:
            check(len(seen)<MAX_FILES and valid(e.name) and Path(e.name).suffix.lower() in EXTENSIONS[item['category']]
                  and not re.search(r'(?i)(backup|rollback|secret|password|private|credential|token|\.part\b|\.env\b)',e.name),
                  '含非托管内容或超出文件数上限')
            st = e.stat(follow_symlinks=False)
            check_regular(st,root)
            total += st.st_size
            check(total <= LIMIT,'超出托管容量上限')
            seen[e.name] = fields(st)
    # Moving the root changes its ctime only. Child metadata remains pinned across the move.
    return digest(encode([fields(root)[:-1],fields(marker),fields(os.fstat(tmp)),seen]).encode()), seen


def scan_managed(state, base, report, now):
    """Only run during a queued scan. Reconcile older jobs from the independent lease journal."""
    if not (state/STORE).exists():
        return
    with registry(state) as db:
        items = {r['path']:r for r in managed(db).values()}
    for row in report['rows']:
        item = items.get(row['path'])
        if not item or row['kind'] != 'job':
            continue
        row.update(category=item['category'],managed=item['id'])
        try:
            with locked(base,Path(item['path']),item) as handles:
                seal,_ = manifest(handles,item)
                check(fingerprint(handles[3])==row['identity'],'目录已变化')
            row['seal'] = seal
            if not row['job'] and item['released'] and not item['busy']:
                row.update(job=dict(id=item['owner'],project=item['project'],status=item['outcome'],ended=item['released']))
                if row['risks']==['缺少匹配的调度记录'] and item['outcome'] in ('done','failed'):
                    row.update(status='review',risks=['核实交付与恢复需要'])
        except FAILURES:
            row.update(status='hold',risks=['托管内容、锁或回执不符合要求']+row['risks'])


def rename(parent, old, new, st):
    """Atomic no-replace on Linux; fail closed on unsupported platforms or filesystems."""
    def expected(name):
        return os.path.samestat(st, os.stat(name,dir_fd=parent,follow_symlinks=False))
    check(expected(old),'移动前目录身份变化')
    call = getattr(ctypes.CDLL(None,use_errno=True),'renameat2',None)
    check(call is not None and call(parent,os.fsencode(old),parent,os.fsencode(new),1)==0,
          '目标已存在或不支持安全移动')
    os.fsync(parent)
    check(expected(new),'移动后目录身份变化')


def purge(handles, item, path, expected):
    parent,fd,tmp,root,marker = handles
    seal, files = manifest(handles,item)
    check(seal==expected,'隔离期间内容已变化')
    for name, info in files.items():
        check(fields(os.stat(name,dir_fd=tmp,follow_symlinks=False))==info, '文件身份变化')
        os.unlink(name,dir_fd=tmp)
    check(not os.listdir(tmp) and os.path.samestat(os.fstat(tmp),os.stat('tmp',dir_fd=fd,follow_symlinks=False)),
          '临时目录仍有内容或已更换')
    os.rmdir('tmp',dir_fd=fd)
    check(fields(os.stat(MARKER,dir_fd=fd,follow_symlinks=False))==fields(marker),'回执身份变化')
    os.unlink(MARKER,dir_fd=fd)
    check(not os.listdir(fd) and os.path.samestat(root,os.stat(path.name,dir_fd=parent,follow_symlinks=False)),
          '隔离目录仍有内容或已更换')
    os.rmdir(path.name,dir_fd=parent)
    os.fsync(parent)
    check(absent(path),'原隔离目录仍然存在')


def guarded(item, path, config, mode, now, modified, *, restoring=False):
    check(item and not item['busy'] and item['released'] and item['outcome'] in ('done','failed')
          and item['uid']==os.getuid() and item['path']==str(path),'任务归属、引用或执行状态异常')
    if restoring:
        # Extending a hold must never delay a manual return of an intact directory.
        check(mode=='manual', '仅允许人工申请恢复')
        return
    due = retention.retention_due(dict(kind='job',category=item['category'],modified=modified,
            job=dict(ended=item['released'],status=item['outcome'])),config)
    check(due is not None and now>=due,'尚未到复核时间')
    if mode=='auto':
        check(config['automatic'] and item['created'] > config['enabledAt'],'未开启自动回收或属于历史目录')


def prepare_auto(state, report, now):
    """No automatic enrollment of historic paths, previous manual decisions or non-managed resources."""
    with registry(state,write=True) as db:
        cfg = retention.policy(db)
        if not cfg['automatic'] or report.get('warnings'):
            return
        items = managed(db)
        deadlines = retention.removal_deadlines(db, report, cfg)
        remaining = MAX_CASES
        for c in db.execute("SELECT * FROM review_cases WHERE status='isolated' AND mode='auto' ORDER BY changed"):
            if not remaining:
                return
            if c['id'] in deadlines and now >= deadlines[c['id']] and (items.get(c['resource']) or {}).get(
                    'created',0) > cfg['enabledAt']:
                retention.transition(db,c,'queued',now,'自动策略已到隔离期限',queued='purge')
                remaining -= 1
        for row in report['rows']:
            if not remaining:
                return
            if not row.get('eligible') or row.get('case'):
                continue
            item = items.get(row.get('managed'))
            if item and item['created'] > cfg['enabledAt']:
                guarded(item,Path(row['path']),cfg,'auto',now,row['modified'])
                retention.record(db,row,'isolate',now,'XDocker','托管资源到期',1,mode='auto')
                remaining -= 1


def case_row(db, cid):
    return db.execute('SELECT * FROM review_cases WHERE id=?',(cid,)).fetchone()


def execute(state,base,cid,report,docker,now):
    """Claim before I/O. After interruption the next pass records uncertainty, never retries removal."""
    with registry(state,write=True) as db:
        c = case_row(db,cid)
        if not c or c['status']!='queued':
            return
        op,mode = c['queued'],c['mode']
        check(op in ('isolate','restore','purge'),'处理类型无效')
        staged = base/('.xdocker-isolated-'+cid)
        original = Path(c['path'])
        path = original if op=='isolate' else staged
        retention.transition(db,c,'working',now,'正在核验',isolated=str(staged))
    started = False
    try:
        check(not report.get('warnings'),'盘点不完整，暂不执行')
        if op=='isolate':
            row = next((r for r in report['rows'] if r['path']==c['path']),None)
            check(row and row.get('seal')==c['seal'] and row.get('managed')==c['resource']
                  and row.get('status')=='review' and row['identity']==json.loads(c['identity'])
                  and not row['parent'], '目录或保留状态已变更')
        else:
            check(c['isolated']==str(staged) and c['isolated_at'] and absent(original),'隔离状态或原位置已变化')
            row = next((r for r in report['rows'] if r['path']==str(staged)),None)
            check(row and not row.get('parent') and set(row['risks']) <= {
                '回执路径或属主不符','缺少匹配的调度记录','缺少任务归属，需人工核实'}, '隔离目录仍在使用或状态未知')
        with registry(state) as db:
            item = managed(db).get(c['resource'])
            config = retention.policy(db)
        guarded(item,original,config,mode,now,row['modified'],restoring=op=='restore')
        if op == 'purge':
            check(now >= c['isolated_at']+config['isolationHours']*3600,'隔离期未结束')
        with locked(base,path,item) as handles:
            check(fingerprint(handles[3])==json.loads(c['identity']) and manifest(handles,item)[0]==c['seal'],
                  '目录或内容已变化')
            warnings = set()
            from workstation_paths import load
            refs, mounts = references(docker,warnings,load(state))
            check(not warnings,'进程、服务或挂载核对不完整')
            mounted(original,refs,mounts)
            mounted(staged,refs,mounts)
            with registry(state,write=True) as db:
                current = case_row(db,cid)
                check(current['status']=='working' and current['version']==c['version']+1
                      and retention.policy(db)==config and managed(db).get(c['resource'])==item,
                      '执行期间策略或引用发生变化')
                check(manifest(handles,item)[0]==c['seal'],'核验期间内容变化')
                started = True
                if op=='purge':
                    purge(handles,item,path,c['seal'])
                    db.execute('UPDATE resources SET removed=? WHERE id=? AND removed IS NULL',(now,c['resource']))
                    retention.transition(db,current,'removed',now,'已核实托管目录消失',queued='',due=None)
                else:
                    target = staged if op=='isolate' else original
                    rename(handles[0],path.name,target.name,handles[3])
                    if op=='isolate':
                        retention.transition(db,current,'isolated',now,'已隔离，可恢复，未释放空间',queued='',
                                             isolated_at=now,due=now+config['isolationHours']*3600)
                    else:
                        retention.transition(db,current,'retain',now,'已恢复至原位置',queued='',isolated=None,
                                             isolated_at=None,mode='manual',due=now+DAY)
            # Never keep an obsolete path or occupancy estimate in the published scan.
            if op == 'restore':
                row.update(id=digest(os.fsencode(original))[:24],path=str(original),
                           job=dict(id=item['owner'],project=item['project'],ended=item['released'],
                                    status=item['outcome']),managed=item['id'],category=item['category'],
                           seal=c['seal'],status='hold',risks=['已恢复，等待项目复核'])
            else:
                if op == 'isolate':
                    # The next scan sees the new path. Preserve its clock for policy edits in between.
                    report.setdefault('isolatedModified', {})[str(staged)] = row['modified']
                report['rows'].remove(row)
    except FAILURES as exc:
        with registry(state,write=True) as db:
            current = case_row(db,cid)
            if current['status']=='working':
                detail = str(exc) if type(exc) is ValueError else '核验失败，请复查权限、引用和目录'
                status = 'uncertain' if started else ('isolated' if c['isolated_at'] else 'blocked')
                retention.transition(db,current,status,now,detail,queued='',due=now+DAY,mode='manual',
                                     isolated=str(staged) if started or c['isolated_at'] else None)


def interrupted(db, base, c, now):
    """Reconstruct an interrupted rename from both names and an exact inventory. Never retry a purge."""
    try:
        staged = base/('.xdocker-isolated-'+c['id'])
        original = Path(c['path'])
        check(str(staged)==c['isolated'] and original.parent==base and absent(original)!=absent(staged),
              '移动结果不唯一')
        where = original if absent(staged) else staged
        item = managed(db)[c['resource']]
        with locked(base,where,item) as handles:
            check(fingerprint(handles[3])==json.loads(c['identity']) and manifest(handles,item)[0]==c['seal'],
                  '内容已变化')
        if where==original:
            retention.transition(db,c,'retain',now,'中断后核实目录仍在原位',mode='manual',isolated=None,
                                 isolated_at=None,queued='',due=now+DAY)
        else:
            retention.transition(db,c,'isolated',now,'中断后已核实隔离内容，重新计算保护期',mode='manual',
                                 isolated_at=now,queued='',due=now+retention.policy(db)['isolationHours']*3600)
    except FAILURES:
        retention.transition(db,c,'uncertain',now,'上次执行中断，请人工核实两处路径',mode='manual',queued='')


def process(state,base,report,docker):
    """Runs only inside the existing serialized queued inventory. A read-only node cannot execute."""
    if not (state/STORE).exists():
        return
    now = int(time.time())
    scan_managed(state,base,report,now)
    with registry(state) as db:
        if not retention.ready(db):
            return
        config = retention.policy(db)
    if config['automatic']:
        import copy
        from resource_leases import ledger_view
        assessed = copy.deepcopy(report)
        ledger_view(state,assessed['rows'],now)
        retention.history(state,assessed,now)
        prepare_auto(state,assessed,now)
    with registry(state,write=True) as db:
        for c in db.execute("SELECT * FROM review_cases WHERE status='working'").fetchall():
            interrupted(db,base,c,now)
        pending = [r[0] for r in db.execute("""SELECT id FROM review_cases WHERE status='queued'
                  ORDER BY changed,rowid LIMIT ?""",(MAX_CASES,))]
    for cid in pending:
        execute(state,base,cid,report,docker,int(time.time()))
