"""Independent checks for a single project operation. This module never removes a path."""
import fcntl
import os
from pathlib import Path
import re
import stat

from artifact_registry import digest, encode
from reclaim import check_regular, fields, mounted
from resource_leases import check
from temporary_scan import DAY, directory, fingerprint, references
from temporary_scope import file_type

# Keep checks cheap and bounded in the console. Larger or mixed sets require a project-specific review.
MAX_FLAT = 256
ADVISORY = {'缺少任务归属，需人工核实', '核实交付与恢复需要', '人工保留或等待项目复核'}
PROTECTED = re.compile(r'(?i)(?:^|[._-])(backup|rollback|restore|recovery|migrations?|archive|'
                       r'upgrade|current|previous|releases?|versions?|uploads?|database|private|'
                       r'secrets?|credentials?|config|lock(?:ed)?|shared|\.?git|\.?env|production)(?:$|[._-])')


def related(a, b):
    return a == b or a.startswith(b+'/') or b.startswith(a+'/')


def signature(row):
    return digest(encode([row.get(key) for key in (
        'id', 'path', 'identity', 'historyId', 'kind', 'category', 'modified', 'size', 'git', 'job',
        'files', 'links', 'backupEvidence', 'partialModified', 'parent', 'managed', 'reserved'
    )] + [(row.get('lease') or {}).get('resource')]).encode())


def path_info(path, is_file):
    with directory(path.parent) as fd:
        parent = fingerprint(os.fstat(fd))[:3]
        st = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        check(stat.S_ISREG(st.st_mode) if is_file else stat.S_ISDIR(st.st_mode), '原路径类型变化')
        return parent, fields(st)


def output(kind, name, st, parent):
    check_regular(st, parent)
    check(not PROTECTED.search(name) and kind in ('media', 'report', 'scratch'),
          '含非临时内容或保留文件，交由项目专项核实')
    return [fields(st), kind]


def manifest(path, target, *, probe=False):
    """No symlink traversal, database, code, hard links, child trees, receipts or general caches."""
    is_file = target['kind']=='file'
    parent, info = path_info(path, is_file)
    check(parent==target['parent'] and info==target['stat'] and info[2]==os.getuid()
          and info[0]==parent[0], '原对象、属主或上层目录已变化')
    check(not any(PROTECTED.search(n) for n in path.parts), '路径含备份、版本、私有或运行数据线索')
    for folder in path.parents:
        with directory(folder) as fd:
            try:
                os.stat('.git',dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ValueError('Git 工作区内的文件应由项目专项核实')
    entries = {}
    with directory(path.parent if is_file else path) as fd:
        root = os.fstat(fd)
        check(root.st_uid==os.getuid(), '目录属主异常')
        if probe:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def inspect(name, kind):
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            entries[name] = output(kind, name, st, root)
            if probe:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=fd), 'rb') as stream:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    check(fields(os.fstat(stream.fileno())) == fields(st), '核验期间文件已变化')

        if is_file:
            kind = target['category'].removeprefix('file-')
            check(kind==file_type(path.name, True), '文件用途无法核实')
            inspect(path.name, kind)
        else:
            check(fields(root)==info, '目录已更换')
            with os.scandir(fd) as listing:
                for entry in listing:
                    check(len(entries)<MAX_FLAT, '目录超出单次核验上限')
                    inspect(entry.name, file_type(entry.name))
    check(path_info(path,is_file)==(parent,info), '核验期间目录或文件已变化')
    return digest(encode(entries).encode()), {item[1] for item in entries.values()}


def pin(row):
    path = Path(row['path'])
    parent, info = path_info(path,row['kind']=='file')
    check([info[i] for i in (0,1,2,5)]==row['identity'] and not row.get('changedSinceScan'),
          '对象已变化，请重新盘点')
    item = dict(id=row['id'], path=str(path), kind=row['kind'], category=row.get('category') or row['kind'],
                size=row['size'], parent=parent, stat=info, signature=signature(row),
                resource=(row.get('lease') or {}).get('resource'), modified=row.get('modified',info[5]//10**9))
    if row['kind'] in ('job','artifact','file') and not (row.get('managed') or row.get('lease')):
        try:
            item['seal'], _ = manifest(path, item)
        except (ValueError,OSError):
            pass  # Remains reviewable, never authorizable.
    return item


def unchanged(item, row):
    check(row and item['signature']==signature(row) and not row.get('changedSinceScan'),
          '原盘点对象或引用发生变化，请重新复核')
    check(path_info(Path(item['path']),item['kind']=='file')==(item['parent'],item['stat']),
          '路径已被替换或内容已变化，请重新复核')


def registered(db, path):
    # A parent, nested resource or previously unknown registration also fences the operation.
    for record in db.execute('SELECT path FROM resources WHERE removed IS NULL'):
        if related(path,record[0]):
            return True
    for record in db.execute('SELECT root FROM artifact_clients'):
        if related(path,record[0]):
            return True
    return False


def reasons(context, flow, item):
    """The project recommendation never removes an inventory blocker."""
    report, now = context.report, context.now
    why = []
    if not 0<=now-report.get('at',0)<=context.lifetime:
        why.append('盘点已过期，请重新盘点')
    why.extend(report.get('warnings',[]))
    tracking = report.get('tracking') or {}
    if not tracking or tracking.get('gaps') or tracking.get('omitted'):
        why.append('文件追踪存在缺口')
    client = context.clients.get(flow.get('client'))
    if not client or client['project']!=flow['project'] or client['stamp']!=flow['stamp']:
        why.append('缺少有效的原项目复核凭据')
    if flow.get('manual'):
        why.append('人工转录须由项目工具重新领取并独立回复')
    if item['kind'] not in ('job','artifact','file') or item['category']=='file-partial':
        why.append('源码、工作树、依赖缓存、版本或未完成文件须走项目专项流程')
    if item.get('resource'):
        why.append('登记资源需按原工具的资源协议处理')
    if not item.get('seal'):
        why.append('超出可单独核验的临时输出范围')
    try:
        primary = flow['items'][0]
        root = context.row(primary)
        unchanged(primary,root)
        row = context.row(item)
        if item!=primary:
            unchanged(item,row)
        if row.get('job') and (not row['job'].get('ended') or row['job']['status'] not in ('done','failed')):
            why.append('原任务未正常结束')
        if row.get('holders') or row.get('lease') or row.get('managed') or row.get('reserved'):
            why.append('存在引用、托管或保留要求')
        if row.get('git') or row.get('links') or row.get('backupEvidence') or row.get('partialModified'):
            why.append('含代码、链接、备份或未完成文件')
        if (row.get('reviewAt') or 0)>now:
            why.append('仍在保留期')
        why.extend(risk for risk in row.get('risks',[]) if risk not in ADVISORY)
        if row['kind']=='file' and row.get('parent'):
            enclosing = context.rows.get(row['parent'])
            if not enclosing or enclosing.get('managed') or enclosing.get('lease') or enclosing.get('changedSinceScan'):
                why.append('上层目录无法单独核实')
            elif enclosing['kind'] not in ('job','artifact') or set(enclosing['risks'])-ADVISORY:
                why.append('上层目录含受保护内容或使用引用')
        if item.get('seal'):
            seal, types = manifest(Path(item['path']),item)
            if seal!=item['seal']:
                why.append('临时文件清单已变化')
            policy = context.reviews['policy']
            delays = [policy[k+'Days']*DAY for k in ('media','report') if k in types]
            if row['kind']=='artifact':
                delays.append(policy['artifactDays']*DAY)
            if now < max(item['modified'],(row.get('job') or {}).get('ended') or 0)+max(delays,default=0):
                why.append('输出文件仍在保留期')
    except (OSError,ValueError,KeyError,TypeError):
        why.append('原对象、上层路径、内容或盘点结果已变化，须重新复核')
    return list(dict.fromkeys(why))


def live(item):
    """Only called by the original holder immediately before the project tool acts."""
    warnings = set()
    refs, mounts = references(True,warnings)
    check(not warnings, '实时进程、容器或服务检查不完整')
    path = Path(item['path'])
    mounted(path,refs,mounts)
    check(manifest(path,item,probe=True)[0]==item['seal'], '文件内容或身份已变化')


def absent(item):
    path = Path(item['path'])
    with directory(path.parent) as parent:
        check(fingerprint(os.fstat(parent))[:3]==item['parent'], '原父目录身份已变化')
        try:
            os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
    raise ValueError('原路径仍存在或已复用，不能确认回收')
