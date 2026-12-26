"""Private index of observations. It cannot enroll a path or grant permission to remove it."""
from contextlib import closing, contextmanager
import hashlib
import os
from workstation_paths import layout
from pathlib import Path
import re
import sqlite3
import stat
import time

from build_config import private
from host_metrics import read_json
from resource_leases import registry, STORE
from temporary_scan import directory, extra_mount, fingerprint
from process_occupancy import matched
from directory_coverage import PROTECTED, INHERITED, PARTIAL_PARENT
from temporary_scope import file_type, safe_name, summary_group, visible_file

STORE_NAME = 'temporary-history.sqlite3'
NS = 10**9
# Filter before sorting, pagination and search. Older private indexes can contain names
# which current discovery only counts. Never expose them by requesting an old number.
VISIBLE = "(file=0 OR visible_file(path))"
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS seen(
 n INTEGER PRIMARY KEY, path TEXT NOT NULL, identity TEXT NOT NULL, kind TEXT NOT NULL,
 parent TEXT NOT NULL, file INTEGER NOT NULL, origin TEXT NOT NULL, first INTEGER NOT NULL,
 last INTEGER NOT NULL, modified INTEGER, size INTEGER, job TEXT NOT NULL, project TEXT NOT NULL,
 ended INTEGER, result TEXT NOT NULL DEFAULT '', scanned INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS current_path ON seen(path) WHERE ended IS NULL;
CREATE INDEX IF NOT EXISTS by_parent ON seen(parent,file);
CREATE INDEX IF NOT EXISTS by_path ON seen(path,n);
CREATE INDEX IF NOT EXISTS by_time ON seen(first,n);
CREATE INDEX IF NOT EXISTS by_end ON seen(ended);
"""
ERRORS = (OSError, ValueError, sqlite3.Error, KeyError, TypeError, OverflowError)


def path_id(p):
    return hashlib.sha256(os.fsencode(p)).hexdigest()[:24]


@contextmanager
def index(state, *, write=False, timeout=4):
    private(state)
    path = state/STORE_NAME
    if write:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        os.close(fd)
    st = path.lstat()
    if not (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
            and not st.st_mode & 0o077):
        raise ValueError('文件追踪索引权限异常')
    with closing(sqlite3.connect(path.as_uri()+('?mode=rw' if write else '?mode=ro'),
                               uri=True, timeout=timeout)) as db:
        db.row_factory = sqlite3.Row
        db.create_function('visible_file',1,visible_file,deterministic=True)
        if write and not db.execute("SELECT 1 FROM sqlite_master WHERE name='seen'").fetchone():
            db.executescript(SCHEMA)
        if write:
            db.execute('PRAGMA max_page_count=131072')  # 512 MiB with default 4 KiB pages
        with db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db


def current(db, path):
    return db.execute('SELECT * FROM seen WHERE path=? AND ended IS NULL',(path,)).fetchone()


def ended(db, path, at, reason='missing'):
    # A disappearance does not prove disposal. Only the independent resource registry can do that.
    db.execute('UPDATE seen SET ended=?,result=? WHERE path=? AND ended IS NULL AND last<=?',
               (at,reason,path,at))


def observe(db, path, kind, ident, size, at, origin, *, parent='', file=False, job='', project='',
            scanned=False, birth=False):
    """One entry per lifetime, not per write. Stale scans cannot reopen a more recent exit."""
    if file and not visible_file(path):
        return None
    token = '-'.join(map(str,ident[:3])) if ident else ''
    modified = ident[3] if ident else None
    before = current(db,path)
    if before and before['last'] > at:
        return before
    if before and ((token and before['identity'] and token!=before['identity']) or
                   before['file']!=int(file) or job and before['job'] and job!=before['job']
                   or birth and not token and before['identity'] and not before['job']):
        ended(db,path,at,'replaced')
        before = None
    if before:
        db.execute("""UPDATE seen SET identity=?,last=?,modified=coalesce(?,modified),size=coalesce(?,size),
            kind=?,parent=?,job=?,project=?,scanned=? WHERE n=?""",
            (token or before['identity'],at,modified,size,kind if scanned or not before['scanned'] else before['kind'],
             parent or before['parent'],job or before['job'],project or before['project'],
             at if scanned else before['scanned'],before['n']))
    else:
        if db.execute('SELECT ended FROM seen WHERE path=? AND ended>? LIMIT 1',(path,at)).fetchone():
            return None
        db.execute("""INSERT INTO seen(path,identity,kind,parent,file,origin,first,last,modified,size,job,project,scanned)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (path,token,kind,parent,int(file),origin,at,at,modified,size,job,project,at if scanned else 0))
    return current(db,path)


def registration(state,path,identity,kind,job):
    """Mirror a verified receipt after the lease commit, never while holding the lease lock."""
    if not (state/STORE_NAME).exists():
        return
    at = time.time_ns()
    with directory(path) as fd:
        ident = fingerprint(os.fstat(fd))
    if tuple(ident[:3])!=identity:
        return
    with index(state,write=True,timeout=.25) as db:
        entry = observe(db,str(path),kind,ident,None,at,'job',job=job['id'],project=job['project'])
        if entry:
            db.execute("""UPDATE seen SET job=?,project=? WHERE parent=? AND job='' AND ended IS NULL
                       AND file=1 AND first>=?""",(job['id'],job['project'],path_id(path),entry['first']))


def visit_row(db,row,at,origin):
    job = row.get('job') or {}
    return observe(db,row['path'],row['kind'],row['identity'],row['size'],at,origin,
                   parent=row.get('parent',''),job=job.get('id',''),project=job.get('project',''),scanned=True)


def link_observation(db, row, started, origin):
    """A late scan can cite an earlier lifetime but cannot reopen it or borrow a replacement's ID."""
    record = visit_row(db, row, started, origin)
    if not record or record['last'] > started:
        row.update(changedDuringScan=True, changedSinceScan=True, status='hold', eligible=False)
        row['risks'] = ['盘点期间已变化，请核对追踪记录']+row.get('risks', [])
        # Only the directory present at the scan boundary can establish its first observation.
        # Never use a matching basename or a new task occupying the same slot.
        if not record or record['first'] > started:
            record = db.execute("""SELECT * FROM seen WHERE path=? AND file=0 AND first<=? AND ended>?
                                   ORDER BY n DESC LIMIT 1""", (row['path'], started, started)).fetchone()
        job = (row.get('job') or {}).get('id')
        if (not record or record['file'] or record['identity'] != '-'.join(map(str,row['identity'][:3]))
                or (job and record['job'] and record['job'] != job)):
            return
    row.update(firstSeen=record['first']//NS, origin=record['origin'], historyId=record['n'])


def start(state):
    """Import the last successful inventory exactly once, without attributing invented creation times."""
    with index(state,write=True) as db:
        if db.execute("SELECT 1 FROM settings WHERE key='started'").fetchone():
            return
        try:
            previous = read_json(state/'temporary.json')
        except FileNotFoundError:
            previous = {}
        for row in previous.get('rows',[]):
            visit_row(db,row,previous['at']*NS,'baseline')
        db.execute("INSERT INTO settings VALUES('started',?)",(time.time_ns(),))


def reconcile(state, scanner, report, started):
    start(state)
    rows = {r['id']:r for r in report['rows']}
    present = {r['path'] for r in rows.values()}
    present.update(f[0] for f in scanner.files)
    with index(state) as db:
        first = not db.execute("SELECT 1 FROM settings WHERE key='baseline'").fetchone()
        pending = [(r['path'],r['identity']) for r in db.execute(
            'SELECT path,identity FROM seen WHERE ended IS NULL AND last<=? AND '+VISIBLE,(started,)) if r['path'] not in present]
    missing = []
    for name, identity in pending:
        path = Path(name)
        if (not layout(scanner.data).scope(path) or '..' in path.parts or
                extra_mount(scanner.data,path,scanner.mounts)):
            continue
        try:
            with directory(path.parent) as fd:
                match = os.stat(path.name,dir_fd=fd,follow_symlinks=False)
            if identity and '-'.join(map(str,fingerprint(match)[:3]))!=identity:
                missing.append((name,'replaced'))
        except FileNotFoundError:
            missing.append((name,'missing'))
        except (ValueError,OSError):
            # A gap, a permission failure or a symbolic ancestor is not evidence of absence.
            continue
    origin = 'baseline' if first else 'scan'
    # Never hold a writer across filesystem reads. Commit small batches so new events can interleave.
    for i in range(0,len(scanner.files),500):
        with index(state,write=True) as db:
            for path,kind,ident,size,parent in scanner.files[i:i+500]:
                job = (rows.get(parent) or {}).get('job') or {}
                observe(db,path,kind,ident,size,started,origin,file=True,parent=parent,scanned=True,
                        job=job.get('id',''),project=job.get('project',''))
    with index(state,write=True) as db:
        for path,result in missing:
            ended(db,path,started,result)
        for row in rows.values():
            link_observation(db, row, started, origin)
        db.execute("INSERT OR IGNORE INTO settings VALUES('baseline',?)",(started,))
        db.execute("INSERT OR REPLACE INTO settings VALUES('scan',?)",(started,))
    holders = file_references(scanner)
    report['tracking'] = dict(holders=holders,files=len(scanner.files),gaps=sorted(scanner.file_gaps),roots=len(scanner.boundaries),
                              paths=sorted(scanner.boundaries)[:512],omitted=scanner.omitted,
                              first=first,at=started//NS)


def summary(state, report=None):
    try:
        watch = read_json(state/'temporary-watch.json', 65536)
    except FileNotFoundError:
        watch = {}
    now = int(time.time())
    watch['running'] = bool(watch.get('active') and 0<=now-watch.get('at',0)<100)
    periodic = set(watch.pop('periodic', []))
    watch['periodicCount'] = len(periodic)
    if report is not None:
        pending = periodic - set(report.get('directoryCheck',{}).get('settled',[]))
        watch['pendingBoundaries'] = len(pending)
        if pending:
            watch.setdefault('gaps',[]).append('受限目录新增或已变化，请重新核验目录')
    if not (state/STORE_NAME).exists():
        return dict(ready=False,watch=watch)
    with index(state) as db:
        times = {r['key']:r['value']//NS for r in db.execute('SELECT * FROM settings')}
        row = db.execute("""SELECT count(*) AS total, count(ended) AS gone, count(*) FILTER(WHERE file=1) AS files,
                 count(*) FILTER(WHERE origin='baseline') AS baselineCount,
                 count(*) FILTER(WHERE origin!='baseline') AS arrivals,
                 count(*) FILTER(WHERE ended IS NULL AND scanned!=last) AS pending FROM seen WHERE """+VISIBLE).fetchone()
        return dict(ready=True,watch=watch,**times,**dict(row))


def options(args):
    values = dict(args)
    if values.keys()-{'q','scope','parent','page','size','kind','period'}:
        raise ValueError('不支持的追踪查询')
    page, size = int(values.get('page',1)), int(values.get('size',20))
    query, scope = values.get('q','').strip(), values.get('scope','all')
    parent, kind, period = values.get('parent',''), values.get('kind',''), values.get('period','')
    if (not 1<=page<=100000 or size not in (20,50,100) or len(query)>256 or query and not query.isprintable()
           or scope not in ('all','directories','files','gone','present','pending','registry')
           or period not in ('','baseline','arrivals','event','scan','job')
           or kind not in ('','media','report','scratch','partial','job','tree','copy','dependency','artifact','release','cache')
           or parent and not re.fullmatch('[a-f0-9]{24}',parent)
           or scope=='registry' and (parent or period)):
        raise ValueError('追踪条件无效')
    return page,size,query,scope,parent,kind,period


def history(state, args):
    """No client paths or SQL identifiers. Search only within cached, private observations."""
    page,size,query,scope,parent,kind,period = options(args)
    registered = scope=='registry'
    if not (state/(STORE if registered else STORE_NAME)).exists():
        return dict(items=[],total=0,page=1,size=size,ready=False)
    where, params = [], []
    if registered:
        table = 'resources r LEFT JOIN leases l ON r.id=l.resource AND r.owner=l.job'
        cols = """r.id AS resource,r.path,r.kind,r.owner AS job,r.created AS first,l.project,l.source,l.outcome,
                  l.released,r.removed, 'registry' AS origin,r.tool"""
        order = 'r.created DESC,r.rowid DESC'
        search = "r.path || ' ' || coalesce(r.owner,'') || ' ' || r.id || ' ' || coalesce(l.project,'') || ' ' || coalesce(r.tool,'')"
    else:
        table = 'seen'
        where.append(VISIBLE)
        cols = """n,path,kind,parent,file,origin,first/1000000000 AS first,last/1000000000 AS last,modified/1000000000 AS modified,
                  size,job,project,ended/1000000000 AS ended,result,scanned/1000000000 AS scanned,scanned!=last AS changed"""
        order = 'seen.first DESC,n DESC'
        search = "path || ' ' || job || ' ' || project"
        if scope!='all':
            where.append(dict(directories='file=0',files='file=1',gone='ended IS NOT NULL',
                              present='ended IS NULL',pending='scanned!=last AND ended IS NULL')[scope])
        if parent:
            where.append('parent=? AND file=1')
            params.append(parent)
        if period=='arrivals':
            where.append("origin!='baseline'")
        elif period:
            where.append('origin=?')
            params.append(period)
    if kind:
        where.append('kind=?')
        params.append(kind)
    if query:
        where.append('instr(lower('+search+'),lower(?))>0')
        params.append(query)
    sql = ' FROM '+table+(' WHERE '+' AND '.join(where) if where else '')
    with (registry(state) if registered else index(state)) as db:
        total = db.execute('SELECT count(*)'+sql,params).fetchone()[0]
        page = min(page,max(1,(total+size-1)//size))
        if scope=='directories' and query.startswith('/'):
            # A deep link can also match children. Keep the requested directory on page one.
            order = '(path=?) DESC,'+order
            params.append(query)
        items = [dict(r) for r in db.execute('SELECT '+cols+sql+' ORDER BY '+order+' LIMIT ? OFFSET ?',
                                              (*params,size,(page-1)*size))]
    return dict(items=items,total=total,page=page,size=size,ready=True)

def capture_job(state,path,job,project,*,kind='job'):
    """Capture outputs just before the task owner handles them, even between inventories."""
    from temporary_scope import AVOID,STAGING
    at = time.time_ns()
    seen, count = [],0
    def walk(folder,depth):
        nonlocal count
        with directory(folder) as fd, os.scandir(fd) as entries:
            for entry in entries:
                count += 1
                if count>4096:
                    return
                if not safe_name(entry.name) or entry.name in AVOID-STAGING or entry.name.startswith('.'):
                    continue
                st = entry.stat(follow_symlinks=False)
                if st.st_dev != identity[0]:
                    continue
                if stat.S_ISDIR(st.st_mode) and depth<4 and not summary_group(entry.name):
                    walk(folder/entry.name,depth+1)
                elif stat.S_ISREG(st.st_mode):
                    category = file_type(entry.name,True)
                    if category:
                        seen.append((str(folder/entry.name),category,fingerprint(st),st.st_blocks*512))
    with directory(path) as fd:
        identity = fingerprint(os.fstat(fd))
    if kind=='job':
        for folder in [path/'tmp',path/'output']:
            if folder.exists():
                walk(folder,0)
    else:
        walk(path,0)
    with index(state,write=True) as db:
        observe(db,str(path),kind,identity,None,at,'job',job=job,project=project)
        for name,category,ident,size in seen:
            observe(db,name,category,ident,size,at,'job',parent=path_id(path),file=True,job=job,project=project)
        if count>4096:
            db.execute("INSERT OR REPLACE INTO settings VALUES('limited',?)",(at,))


def finish_job(state,path,job):
    with index(state,write=True) as db:
        db.execute("""UPDATE seen SET ended=?,result='job' WHERE job=? AND ended IS NULL
                     AND (path=? OR parent=?)""",(time.time_ns(),job,str(path),path_id(path)))



def protect_changes(state, report):
    """A post-scan observation may invalidate a suggestion. It cannot make a row eligible."""
    if not report.get('tracking'):
        return
    rows = {row.get('historyId'):row for row in report['rows'] if row.get('historyId')}
    if not rows:
        return
    with index(state) as db:
        when = db.execute("SELECT value FROM settings WHERE key='scan'").fetchone()
        if not when or when[0]//NS!=report['tracking']['at']:
            raise ValueError('盘点索引正在更新')
        recent = set()
        # Limit to paths below known inventory IDs. A large batch cannot turn an unknown into an approval.
        for rec in db.execute("""SELECT DISTINCT parent FROM seen WHERE file=1 AND parent!=''
                                 AND (last>? OR ended>?)""",(when[0],when[0])):
            recent.add(rec[0])
        closed, modified = set(), set()
        ids = list(rows)
        for pos in range(0,len(ids),400):
            block = ids[pos:pos+400]
            for rec in db.execute('SELECT n,last,ended FROM seen WHERE n IN ('+
                                  ','.join('?'*len(block))+')',block):
                if rec['ended']:
                    closed.add(rec['n'])
                elif rec['last']>when[0]:
                    modified.add(rec['n'])
        for key,row in rows.items():
            if key in closed or key in modified or row['id'] in recent:
                reason = '原路径已消失或替换，请重新盘点' if key in closed else '盘点后文件有变动，请重新盘点'
                row['risks'] = [reason]+row['risks']
                row.update(status='hold',eligible=False,changedSinceScan=True)


def file_references(scanner):
    """Store only positive reference evidence for the small minority of paths held open."""
    matches = {}
    for name,_,_,_,_ in scanner.files:
        path = Path(name)
        refs = set(scanner.refs.get(path,()))
        hits = matched(scanner.refs, path)
        if hits:
            refs.add('进程引用')
            refs.update('进程 PID '+str(pid) for pid in hits)
        if refs:
            matches[path_id(path)] = sorted(refs)[:12]
            if len(matches)>=256:
                scanner.file_gaps.add('使用中文件明细达到上限')
                break
    return matches


def explain_files(data,report,config):
    info = report.get('tracking',{})
    details = info.get('holders',{})
    for item in data['items']:
        if item.get('file') and not item['ended']:
            item['holders'] = details.get(path_id(item['path']),[])
            if item['kind']=='partial':
                if item.get('modified'):
                    item['reviewAt'] = item['modified'] + config['partialHours']*3600
                item['protected'] = True


def advise(report, now, complete=True):
    """Presentation only. Isolation eligibility still comes exclusively from retention and reclaim."""
    active = {'运行中','进程引用','服务引用','容器挂载','上级容器挂载','挂载点','仍有任务引用'}
    doubtful = {'扫描不完整',PARTIAL_PARENT,'属主不同','资源登记不可读','登记与盘点身份不符，需重新核对',
                '任务中断，需核实现场','回执无效','回执不可读','回执格式无效','回执路径或属主不符',
                '续租中断，需核实使用者','托管内容、锁或回执不符合要求','进程、挂载或目录核对不完整'}
    protected = {'含数据、配置或回退线索','含 Git 元数据','含硬链接','含特殊文件','含源码线索',
                 '含业务数据或附件暂存区','含源码、文档或样例资源','含依赖缓存或浏览器环境',
                 '含构建交付文件','外部软链','存在未确认推送的提交','包含独立资源','有本地修改或未跟踪文件'}
    for row in report.get('rows',[]):
        lease,risks = row.get('lease') or {}, set(row.get('risks',[]))
        case = row.get('case') or {}
        if lease.get('active') or risks & active:
            decision,step = 'active','等待使用者归还，重新盘点后再核对'
        elif row.get('changedDuringScan'):
            decision,step = 'unknown','核对该路径的追踪记录和原任务回执，重新盘点'
        elif '扫描不完整' in risks or PARTIAL_PARENT in risks:
            decision,step = 'unknown','查看目录核验，待目录稳定或节点恢复后重新体检'
        elif PROTECTED in risks or INHERITED in risks:
            decision,step = 'protected',('上层含受限目录，随上层保留' if INHERITED in risks
                                         else '含受限目录，查看目录核验并交由所属项目复核')
        elif row.get('backupEvidence') or row.get('partialAt'):
            decision,step = 'protected','核对备份验收、唯一副本和写入状态，由项目归档'
        elif row['kind'] in ('release','tree','copy','dependency') or risks & protected or row.get('reserved'):
            step = {'tree':'由仓库维护者核对合并、忽略项和占用后处理工作树',
                    'dependency':'由项目或缓存工具核对共享使用者后处理',
                    'release':'保留运行、回退和保护版本，由项目工具核对并回报'}.get(
                        row['kind'],'核对独有文件、链接和嵌套目录，由项目负责人处理')
            decision = 'protected'
        elif '回执路径或属主不符' in risks:
            reason = {'owner':'回执账号与执行账号不符','path':'回执路径与当前目录不符',
                      'both':'回执路径和账号均不符'}.get(row.get('receiptMismatch'),'回执路径或账号不符')
            decision,step = 'unknown',reason+'。保留原目录，请项目负责人核对原任务和移交记录'
        elif not complete or row.get('changedSinceScan') or lease.get('uncertain') or risks & doubtful:
            decision,step = 'unknown','补查占用、回执或扫描缺口，重新盘点'
        elif row.get('eligible'):
            decision,step = 'ready','勾选后预览并申请隔离，可在回收站恢复'
        elif (row.get('reviewAt') or 0)>now or (case.get('due') or 0)>now or case.get('status') in (
                'queued','working','isolated'):
            decision,step = 'waiting','等待保护期结束或查看已有处理记录'
        elif row['status']=='review' and not row.get('managed'):
            decision,step = 'review','登记项目复核，确认归属与保留要求后由项目工具处理'
        else:
            decision,step = 'unknown','查看保留原因，补齐证据后再复核'
        row.update(decision=decision,step=step)


def file_preview(state,report,records,ids):
    """Resolve opaque file IDs against the most recent complete scan. Never grant removal rights."""
    import retention
    from resource_leases import check
    check(isinstance(ids,list) and 1<=len(ids)<=100 and all(type(k) is int and 0<k<2**63 for k in ids)
          and len(set(ids))==len(ids),'请选择 1 至 100 个不同的文件编号')
    owners = {r['id']:r for r in report['rows']}
    cases = {c['id']:c for c in records['cases']}
    selected, items, total = [], [],0
    with index(state) as db:
        last = db.execute("SELECT value FROM settings WHERE key='scan'").fetchone()
        check(last and last[0]//NS==report.get('tracking',{}).get('at'),'请等待重新盘点完成')
        files = [db.execute('SELECT * FROM seen WHERE n=? AND file=1 AND '+VISIBLE,(key,)).fetchone() for key in ids]
    for f in files:
        check(f and not f['ended'] and f['last']==f['scanned']==last[0],'文件已变化、消失或未盘点，请重新盘点')
        parent = owners.get(f['parent'])
        check(not f['parent'] or parent and not parent.get('managed') and not parent.get('reserved'),
              '托管和隔离内容请按整个托管目录处理')
        path = Path(f['path'])
        with directory(path.parent) as fd:
            st = os.stat(path.name,dir_fd=fd,follow_symlinks=False)
        ident = fingerprint(st)
        check(stat.S_ISREG(st.st_mode) and '-'.join(map(str,ident[:3]))==f['identity']
              and st.st_mtime_ns==f['modified'] and st.st_blocks*512==f['size'],
              '文件身份或内容已变化，请重新盘点')
        row = dict(id=f['n'],path=str(path),identity=ident,kind='file',category='file-'+f['kind'],
                   size=f['size'],eligible=False,project=f['project'],job=(parent or {}).get('job'),
                   modified=st.st_mtime_ns//NS,parent=f['parent'])
        case = cases.get(retention.case_id(row))
        if case:
            row['case'] = dict(id=case['id'],version=case['version'],status=case['status'])
        selected.append(row)
        risks = ['仅登记文件复核，由项目工具处理']
        if parent:
            risks += parent.get('risks',[])
        if f['kind']=='partial':
            risks.insert(0,'未完成文件需核实写入和恢复需要')
        if st.st_nlink>1 or st.st_uid!=os.getuid():
            risks.insert(0,'属主或硬链接关系待核实')
        items.append(dict(id=f['n'],path=str(path),eligible=False,risks=risks,status='hold',size=f['size']))
        total += f['size']
    return dict(revision=report['revision'],rows=selected),dict(items=items,size=total,revision=report['revision'])
