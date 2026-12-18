"""Private local restic runner. No Git writes, publication, service or prune operations."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
import source_scope as scope
import source_cleanup as cleanup
from datetime import datetime
from zoneinfo import ZoneInfo

from source_inventory import checksum, collect, git

ZONE = ZoneInfo('Asia/Shanghai')
GROUPS = ('source', 'private')
DISKS = ('backup1', 'backup2')
HEX = re.compile('[0-9a-f]{64}')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    require(not path.is_symlink(), 'unsafe-state')
    return json.loads(path.read_bytes())


def save(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, 'w') as out:
        json.dump(data, out, ensure_ascii=True)
        out.flush()
        os.fsync(out.fileno())
    os.replace(name, path)


def directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(path.resolve() == path and path.stat().st_uid == os.getuid() and
            not path.stat().st_mode & 0o077, 'private-directory-required')
    return path


def new_archive(config, task):
    base = directory(Path(config['archive']))
    return Path(tempfile.mkdtemp(dir=base, prefix=datetime.now(ZONE).strftime('%Y%m%d-%H%M%S-') + task + '-'))


def check_volume(disk, cfg):
    mount = Path('/mnt')/disk
    require(disk in DISKS and mount.resolve() == mount, 'invalid-mount')
    dev = subprocess.check_output(['findmnt', '-rn', '-t', 'ext4', '-o', 'SOURCE', '-M', str(mount)],
                                  timeout=10, text=True).strip()
    require(Path(dev) == (Path('/dev/disk/by-uuid')/cfg['uuid']).resolve(strict=True), 'wrong-volume')
    free = shutil.disk_usage(mount).free
    require(free > 50 * 1024**3, 'low-space')
    return free


def restic(config, disk, group, args, log, stdout=subprocess.PIPE):
    require(disk in DISKS and group in GROUPS, 'unknown-store')
    cfg = config['devices'][disk]
    check_volume(disk, cfg)
    repo = Path('/mnt')/disk/'xdocker-source-protection'/group
    key = Path(config['keys'])/(disk+'-'+group+'.key')
    require(key.resolve() == key and key.is_file() and not key.stat().st_mode & 0o077, 'unsafe-key')
    require(repo.resolve() == repo and repo.stat().st_dev == (Path('/mnt')/disk).stat().st_dev and
            (repo/'config').is_file(), 'missing-repository')
    env = dict(PATH='/usr/bin:/bin', HOME=os.environ['HOME'], GOMAXPROCS='2',
               RESTIC_REPOSITORY=str(repo), RESTIC_PASSWORD_FILE=str(key),
               RESTIC_CACHE_DIR=str(Path(config['keys'])/'cache'))
    with log.open('ab') as errors:
        identity = subprocess.check_output(['restic','cat','config'], env=env, stderr=errors, timeout=60)
        require(json.loads(identity)['id'] == cfg[group], 'different-repository')
        run = subprocess.run(['restic', *args], env=env, stderr=errors, stdout=stdout, timeout=7200)
        require(run.returncode == 0, 'restic-'+args[0]+'-failed')
        return run.stdout


def make_lists(folder, inventory, files):
    """Write only explicit, NUL-delimited file paths. Never recurse through runtime volumes."""
    save(folder/'inventory.json', inventory)
    with (folder/'manifest.jsonl').open('x') as manifest, (folder/'private.raw').open('xb') as private, \
            (folder/'source.raw').open('xb') as source:
        for p, (group, kind) in sorted(files.items()):
            digest = checksum(p)
            manifest.write(json.dumps([str(p), group, kind, digest, p.lstat().st_mode & 0o777])+'\n')
            (private if group=='private' else source).write(os.fsencode(p)+b'\0')
        for name in ('inventory.json', 'manifest.jsonl'):
            private.write(os.fsencode(folder/name)+b'\0')


def backup(config, disk, folder):
    config = dict(config)
    config.setdefault('_scope', scope.EMPTY)
    config['_backup']=True
    inventory, files = collect(config)
    require(any(g=='source' for g,_ in files.values()), 'empty-protection-scope')
    make_lists(folder, inventory, files)
    record = dict(at=int(time.time()), disk=disk, archive=str(folder),
                  count=len(files), snapshots={}, status='partial')
    for group in GROUPS:
        log = folder/(group+'.errors')
        with (folder/(group+'.jsonl')).open('xb') as out:
            restic(config, disk, group, ['backup', '--no-scan', '--read-concurrency','1',
                   '--json','--group-by','host,tags','--tag','xdocker-source-v1',
                   '--files-from-raw',str(folder/(group+'.raw'))], log, out)
        # restic can exit 0 even when a listed path disappeared.
        require(not log.stat().st_size, 'read-warnings')
        with (folder/(group+'.jsonl')).open('rb') as lines:
            summary = json.loads(next(line for line in lines if b'"summary"' in line))
        sid = summary['snapshot_id']
        require(HEX.fullmatch(sid), 'snapshot-id')
        confirmed = json.loads(restic(config,disk,group,['snapshots','--json',sid],log))
        require(len(confirmed)==1 and confirmed[0]['id']==sid, 'missing-receipt')
        record['snapshots'][group] = sid
        save(folder/'receipt.json',record)
    # Do not mark an active branch switch or removal as a consistent pair.
    after, paths = collect(config)
    if paths.keys() != files.keys() or after != inventory:
        raise ValueError('inventory-changed')
    with (folder/'manifest.jsonl').open() as manifest:
        for line in manifest:
            path, _, _, digest, mode = json.loads(line)
            p = Path(path)
            require(checksum(p)==digest and p.lstat().st_mode & 0o777==mode, 'source-changed')
    record.update(status='complete', finished=int(time.time()),
                  free=check_volume(disk,config['devices'][disk]),
                  paths=[x['dir'] for x in inventory['results'] if not x.get('incomplete')])
    record['scope_versions'] = {row['dir']:row['scope_version'] for row in inventory['results']
                                if row.get('scope_version') and not row.get('incomplete')}
    save(folder/'receipt.json',record)
    # After matching both stores, keep the receipt and encrypted manifest.
    # Avoid accumulating ~56 MiB of local staging lists on every hourly run.
    for name in cleanup.STAGING:
        (folder/name).unlink()
    return inventory, record


def inside(target, original):
    p = Path(original)
    require(p.is_absolute() and '..' not in p.parts, 'invalid-source-path')
    local = target/p.relative_to('/')
    require(local.parent.resolve()==local.parent, 'restore-path-escape')
    return local


def verify(target, evidence):
    """Compare before re-pointing only the restored worktree pointers and object alternates."""
    base = inside(target, evidence)
    inventory = read(base/'inventory.json')
    require(not (base/'manifest.jsonl').is_symlink(), 'invalid-manifest')
    count = 0
    with (base/'manifest.jsonl').open() as manifest:
        for line in manifest:
            path, _, _, expected, mode = json.loads(line)
            p = inside(target, path)
            require(checksum(p)==expected and p.lstat().st_mode & 0o777==mode, 'file-mismatch')
            count += 1
    require(count>0, 'empty-manifest')
    common = {inside(target,p) for p in inventory['common']}
    for shared in common:
        require(shared.resolve()==shared, 'invalid-git-dir')
        # Explicit file lists do not contain empty refs or object directories.
        for subdir in ('refs', 'objects'):
            require(not (shared/subdir).is_symlink(), 'invalid-git-dir')
            (shared/subdir).mkdir(mode=0o700, exist_ok=True)
        alt = shared/'objects/info/alternates'
        if alt.exists():
            require(alt.resolve()==alt, 'unsafe-alternate')
            linked = []
            for raw in alt.read_text().splitlines():
                obj = inside(target,raw) if raw.startswith('/') else (shared/'objects'/raw).resolve()
                require(obj in {s/'objects' for s in common}, 'unknown-alternate')
                linked.append(str(obj))
            alt.write_text(''.join(s+'\n' for s in linked))
    seen = set()
    for row in inventory['results']:
        if not row.get('common'):
            continue
        p = inside(target,row['dir'])
        gd = inside(target,row['gitdir'])
        shared = inside(target,row['common'])
        require(p.resolve()==p and gd.resolve()==gd and shared in common and gd.is_relative_to(shared),
                'invalid-worktree')
        if gd!=shared:
            for pointer, value in [(p/'.git','gitdir: '+str(gd)),(gd/'gitdir',str(p/'.git'))]:
                require(pointer.resolve()==pointer and pointer.is_file(), 'invalid-worktree-link')
                pointer.write_text(value+'\n')
            require((gd/(gd/'commondir').read_text().strip()).resolve()==shared, 'external-git-dir')
        require(git(p,'rev-parse','--path-format=absolute','--git-common-dir')==str(shared), 'wrong-git-dir')
        require(git(p,'rev-parse','--verify','HEAD',optional=True)==row['head'], 'head-mismatch')
        if shared not in seen:
            require(git(p,'for-each-ref','--format=%(refname) %(objectname)') == inventory['common'][row['common']], 'refs-mismatch')
            git(p,'fsck','--connectivity-only','--no-dangling')
            seen.add(shared)
    return {'files':count,'repositories':len(seen),'directories':len(inventory['results'])}


def compare_workspace(config, target, evidence):
    """Compare eligible code at drill time. Never open a live path from a snapshot."""
    folder = inside(target, evidence)
    old = read(folder/'inventory.json')
    current, files = collect(config)
    roots = {row['dir'] for row in current['results']} & {row['dir'] for row in old['results']}
    # Exclude entire missing project roots, private files and Git internals.
    all_roots = {Path(row['dir']) for inv in (old, current) for row in inv['results']}
    def eligible(p):
        root = next((parent for parent in p.parents if parent in all_roots), None)
        return str(root) in roots

    remaining = {p for p, (group, kind) in files.items() if group=='source' and kind!='git'}
    result = dict(at=int(time.time()), changed=0, added=0, absent=0, unknown=0,
                  examples=[], compared=len(roots), unmatched=len(all_roots)-len(roots))

    def record(reason, path):
        result[reason] += 1
        if len(result['examples']) < 80 and len(str(path)) <= 360:
            result['examples'].append([reason, str(path)])

    with (folder/'manifest.jsonl').open() as manifest:
        for line in manifest:
            name, group, kind, digest, mode = json.loads(line)
            p = Path(name)
            if kind=='git' or group!='source':
                remaining.discard(p)
                continue
            if p not in remaining:
                if p not in files and eligible(p):
                    record('absent', p)
                continue
            remaining.remove(p)
            try:
                if p.parent.resolve()!=p.parent:
                    record('unknown', p)
                elif checksum(p)!=digest or p.lstat().st_mode & 0o777 != mode:
                    record('changed', p)
            except (OSError, ValueError):
                record('unknown', p)
    for p in sorted(remaining):
        if eligible(p):
            record('added', p)
    return result


def hold_reason():
    """Defer new work during sustained contention. No live job is interrupted."""
    memory = Path('/proc/meminfo').read_text()
    available = re.search(r'^MemAvailable:\s+(\d+)', memory, re.M)
    if available and int(available[1]) < 12 * 1024**2:
        return '可用内存不足 12 GiB'
    pressure = Path('/proc/pressure/io')
    if pressure.exists():
        full = re.search(r'^full .*?avg60=([\d.]+)', pressure.read_text(), re.M)
        if full and float(full[1]) >= 10:
            return '过去一分钟 I/O 完全阻塞比例达到 10%'
    for proc in Path('/proc').glob('[0-9]*/comm'):
        try:
            if proc.read_text().strip() in ('pg_dump', 'pg_dumpall', 'mysqldump', 'mariadb-dump', 'restic'):
                return '正在执行其他备份'
        except (OSError, UnicodeError):
            continue
    return ''


def event(state, task, status, reason=''):
    item = dict(task=task, status=status, reason=reason, at=int(time.time()))
    state['events'] = [item, *state.get('events', [])][:64]


def restore(config, record, *, folder=None):
    require(record.get('status')=='complete', 'incomplete-pair')
    disk = record['disk']
    folder = folder or new_archive(config,'source-restore-'+disk)
    require(shutil.disk_usage(folder).free>50*1024**3,'restore-space')
    target = directory(folder/'recovered')
    for group in GROUPS:
        sid = record['snapshots'][group]
        require(HEX.fullmatch(sid),'snapshot-id')
        with (folder/(group+'.log')).open('xb') as out:
            restic(config,disk,group,['restore',sid,'--target',str(target),'--verify'],
                   folder/(group+'.errors'),out)
    result = verify(target, record['archive'])
    result.update(disk=disk, at=int(time.time()), archive=str(folder), snapshots=record['snapshots'])
    # A live checkout can change or be offline even after a successful drill.
    try:
        result['comparison'] = compare_workspace(config, target, record['archive'])
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError):
        result['comparison'] = {'unavailable': True}
    save(folder/'verification.json',result)
    return result


def same_drill(state, record, now):
    return any(proof['disk']==record['disk'] and proof['snapshots']==record['snapshots']
               and datetime.fromtimestamp(proof['at'],ZONE).strftime('%Y-%m')==now.strftime('%Y-%m')
               for proof in state['drills'])


def maintain(policy, state, stamp):
    def check_pair(item, folder):
        for group in GROUPS:
            sid = item['snapshots'][group]
            require(HEX.fullmatch(sid),'snapshot-id')
            results = json.loads(restic(policy,item['disk'],group,
                                         ['snapshots','--json',sid],folder/'cleanup.errors'))
            require(len(results)==1 and results[0]['id']==sid,'missing-receipt')

    for item in state.get('temporary',[]):
        if item['status']=='running':
            # Only the lock owner can reach this point after a crash.
            cleanup.finish(policy,item,False)
        elif item['status'] in ('waiting','queued') and max(item.get('due',0),item.get('retry',0))<=stamp:
            if hold_reason():
                return
            try:
                cleanup.release(policy,item,check_pair)
            except (KeyError,TypeError,subprocess.SubprocessError):
                item['status']='review'
            if item['status']=='released':
                event(state,'cleanup','已回收',item['id'][:12])
            break
    cleanup.compact(state)


def due(disk, record, now, daily_hour=4):
    if not record:
        return True
    then = datetime.fromtimestamp(record['finished'], ZONE)
    if disk == 'backup1':
        return now.replace(minute=0,second=0,microsecond=0)>then
    return now.hour >= daily_hour and now.date()>then.date()


def run(base, action):
    """Single writer. Never retry an interrupted restore. Each medium has its own receipt."""
    os.umask(0o077)
    directory(base)
    policy = read(base/'policy.json')
    require(policy['host']==socket.gethostname(), 'wrong-host')
    require(len({policy['devices'][k]['uuid'] for k in DISKS})==2, 'shared-volume')
    with (base/'runner.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            # A poll is advisory. Never consume a request or touch the active writer's state.
            if action != 'tick':
                raise
            print('Source protection is busy. Deferring this poll until the next timer tick.')
            return
        path = base/'report.json'
        state = read(path) if path.exists() else dict(projects=[], history=[], drills=[], errors={}, latest={})
        now = datetime.now(ZONE)
        stamp = int(now.timestamp())
        state.update(heartbeat=stamp, enabled=bool(policy.get('enabled')))
        interrupted = state.pop('running', None)
        if interrupted:
            event(state, interrupted, '中断')
            state['errors']['interrupt'] = '上次执行中断，请核对回执'
        if action=='tick' and state.get('temporary'):
            maintain(policy,state,stamp)
            save(path,state)
        request = base/'request.json'
        scheduled = action=='tick'
        if action=='tick' and request.exists():
            job=read(request)
            action='restore'
        elif action=='tick':
            if not state['enabled']:
                save(path,state)
                return
            prefs=read(base/'settings.json') if (base/'settings.json').exists() else {}
            # One backup at a time. Let the less frequent disk catch up first.
            pending=[d for d in reversed(DISKS) if prefs.get('hourly' if d=='backup1' else 'daily',True)
                     and due(d,state['latest'].get(d),now,prefs.get('daily_hour',4))
                     and stamp-state.get('attempts',{}).get(d,0)>=1800]
            if pending:
                action=pending[0]
            elif prefs.get('monthly',True) and now.day>=2 and now.hour>=5 and state.get('drill_month')!=now.strftime('%Y-%m'):
                rec=state['latest'].get(DISKS[now.month%2])
                if rec and same_drill(state, rec, now):
                    state['drill_month']=now.strftime('%Y-%m')
                    event(state,'monthly','复用本月验证')
                    save(path,state)
                    return
                action='monthly'
            else:
                save(path,state)
                return
        from workstation import Job, enabled
        station = base.parent/'workstation'
        ticket = None
        reason = hold_reason() if scheduled else ''
        if not reason and enabled(station) and action!='scan':
            ticket = Job(station,'XDocker','source-'+action,'backup')
            reason = ticket.acquire(poll=True)
        if reason:
            if not scheduled:
                raise RuntimeError(reason)
            if state.get('deferred', {}).get('reason') != reason:
                event(state, action, '延后', reason)
            state['deferred'] = dict(reason=reason, task=action, at=stamp)
            save(path,state)
            return
        scratch=None
        success=False
        try:
            if state.pop('deferred', None):
                event(state, action, '继续')
            if action=='restore':
                request.rename(base/'last-request.json')
            state['running']=action
            state.setdefault('attempts',{})[action]=stamp
            save(path,state)
            file = base/'scope.json'
            policy['_scope'] = scope.checked(read(file)) if file.exists() or file.is_symlink() else scope.EMPTY
            if action=='scan' or action in DISKS:
                capture = policy['_capture'] = {}
            if action=='scan':
                inventory, _=collect(policy)
            elif action in DISKS:
                check_volume(action,policy['devices'][action])
                folder=new_archive(policy,'source-'+action)
                scratch=cleanup.register(state,folder,'stage',action)
                save(path,state)
                inventory, rec=backup(policy,action,folder)
                state['latest'][action]=rec
                state['history']=([rec]+state['history'])[:512]
            elif action in ('restore','monthly','verify1','verify2'):
                if action=='restore':
                    rec=next((r for r in state['history'] if r['snapshots']['source']==job['snapshot']),None)
                    require(rec is not None, 'snapshot-expired')
                else:
                    disk=DISKS[now.month%2] if action=='monthly' else 'backup'+action[-1]
                    rec=state['latest'][disk]
                    if action=='monthly':
                        state['drill_month']=now.strftime('%Y-%m')
                        save(path,state)
                folder=new_archive(policy,'source-restore-'+rec['disk'])
                directory(folder/'recovered')
                scratch=cleanup.register(state,folder,'manual' if action=='restore' else 'drill',
                                         rec['disk'],rec['snapshots'])
                save(path,state)
                proof=restore(policy,rec,folder=folder)
                proof['resource']=scratch['id']
                proof['paths']=rec['paths']
                proof['source_finished']=rec['finished']
                state['drills']=([proof]+state['drills'])[:48]
            if action=='scan' or action in DISKS:
                catalog = uuid.uuid4().hex
                save(base/'catalog.json', dict(id=catalog, items=capture['items']))
                state.update(projects=capture['projects'], missing=inventory['missing'], scanned=stamp, catalog=catalog)
            success=True
            if state['errors'].pop(action,None):
                event(state,action,'已恢复')
        except Exception as exc:
            message=str(exc)
            code=message if isinstance(exc,ValueError) and re.fullmatch('[a-z0-9-]{1,60}',message) else type(exc).__name__
            event(state,action,'失败',code)
            state['errors'][action]=code
            raise
        finally:
            try:
                if scratch is not None:
                    cleanup.finish(policy,scratch,success)
                    if success and scratch['kind']=='drill' and scratch['status']=='waiting':
                        cleanup.release(policy,scratch,None,immediate=True)
                    cleanup.compact(state)
                state.pop('running',None)
                state['heartbeat']=int(time.time())
                save(path,state)
            finally:
                if ticket:
                    ticket.finish(0 if success else 1)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--base',type=Path,required=True)
    cli.add_argument('action',choices=['tick','scan','verify1','verify2',*DISKS])
    opts=cli.parse_args()
    run(opts.base,opts.action)
