"""Lifecycle of runner-owned scratch files. Never erase a job archive or a snapshot."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import time
import uuid

STAGING = ('private.raw', 'source.raw', 'manifest.jsonl', 'private.jsonl', 'source.jsonl')
DELAY = 24 * 3600


def register(state, folder, kind, disk, pair=None):
    info = folder.lstat()
    item = dict(id=uuid.uuid4().hex, name=folder.name, kind=kind, disk=disk,
                owner=[info.st_dev, info.st_ino], at=int(time.time()), status='running',
                snapshots=pair or {}, size=0)
    if kind!='stage':
        target = (folder/'recovered').lstat()
        item['target'] = [target.st_dev,target.st_ino]
    rows = state.setdefault('temporary', [])
    rows.insert(0, item)
    return item


def folder_for(policy, item):
    root = Path(policy['archive'])
    task = ('source-' if item['kind']=='stage' else 'source-restore-') + item['disk']
    if (item['kind'] not in ('stage','drill','manual') or item['disk'] not in ('backup1','backup2')
            or not re.fullmatch(r'\d{8}-\d{6}-'+task+r'-[a-z0-9_]{8}', item['name'])):
        raise ValueError('invalid-job')
    folder = root/item['name']
    info = folder.lstat()
    if (folder.resolve()!=folder or not stat.S_ISDIR(info.st_mode)
            or [info.st_dev, info.st_ino]!=item['owner'] or info.st_uid!=os.getuid()
            or info.st_mode & 0o077 or root.stat().st_dev!=info.st_dev):
        raise ValueError('unsafe-job')
    if item['kind']!='stage':
        target = (folder/'recovered').lstat()
        if (not stat.S_ISDIR(target.st_mode) or [target.st_dev,target.st_ino]!=item['target']
                or target.st_dev!=info.st_dev):
            raise ValueError('replaced-target')
    return folder


def measure(policy, item):
    """Bind deferred removal to the original tree, including mode/ctime and link identity."""
    folder = folder_for(policy, item)
    device = item['owner'][0]
    digest = hashlib.sha256()
    size = 0
    def visit(p, directory_ok=True):
        nonlocal size
        s = p.lstat()
        if s.st_dev!=device or not (stat.S_ISREG(s.st_mode) or
                  directory_ok and (stat.S_ISDIR(s.st_mode) or stat.S_ISLNK(s.st_mode))):
            raise ValueError('unexpected-file')
        digest.update(os.fsencode(p.name)+b'\0'+str((s.st_ino,s.st_mode,s.st_ctime_ns,s.st_size)).encode())
        size += s.st_blocks * 512
        if stat.S_ISDIR(s.st_mode):
            for child in sorted(p.iterdir()):
                visit(child)
    if item['kind']=='stage':
        for name in STAGING:
            p = folder/name
            if os.path.lexists(p):
                visit(p,False)
    else:
        target = folder/'recovered'
        if target.resolve()!=target or not target.is_dir():
            raise ValueError('invalid-target')
        visit(target)
    return size, digest.hexdigest()


def in_use(folder):
    prefix = str(folder)
    def inside(value):
        return value==prefix or value.startswith(prefix+'/')
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        mount = re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),line.split()[4])
        if inside(mount):
            return True
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if proc.stat().st_uid!=os.getuid():
                continue
            for entry in (proc/'cwd',proc/'root',*(proc/'fd').iterdir()):
                try:
                    if inside(os.readlink(entry)):
                        return True
                except FileNotFoundError:
                    continue
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            # Some sandboxes disallow inspection of unrelated processes.
            continue
    return False


def finish(policy, item, success):
    item['finished'] = int(time.time())
    try:
        item['size'], item['fingerprint'] = measure(policy,item)
    except (ValueError,OSError):
        item['status'] = 'review'
        return
    if success and item['kind']=='stage' and item['size']==0:
        item.update(status='released',released=item['finished'])
    elif item['kind']=='manual':
        item['status'] = 'kept' if success else 'manual_failed'
    else:
        item.update(status='waiting',due=item['finished']+(0 if success else DELAY))


def prepare_directories(target):
    # Go module directories may be 0555. Only change the owner's write bit on
    # opened directories of this disposable tree, never follow a project link.
    device = target.lstat().st_dev
    def failed(error):
        raise error
    for _, _, _, fd in os.fwalk(target, follow_symlinks=False, onerror=failed):
        info = os.fstat(fd)
        if info.st_uid!=os.getuid() or info.st_dev!=device:
            raise ValueError('foreign-directory')
        if not info.st_mode & stat.S_IWUSR:
            os.fchmod(fd, stat.S_IMODE(info.st_mode) | stat.S_IWUSR)


def release(policy, item, check_pair, *, immediate=False):
    """Called under runner.lock. No job name, path or file list is accepted from HTTP."""
    if item['status'] not in ('waiting','queued'):
        return
    now = int(time.time())
    if now < item.get('due',0) or now < item.get('retry',0):
        return
    if item['kind']=='manual' and item['status']!='queued':
        return
    try:
        folder = folder_for(policy,item)
        if item['kind']!='stage' and not immediate:
            check_pair(item, folder)
        if in_use(folder):
            raise OSError('busy')
        if not immediate and measure(policy,item)!=(item['size'],item['fingerprint']):
            raise ValueError('modified')
        if item['kind']=='stage':
            for name in STAGING:
                (folder/name).unlink(missing_ok=True)
        else:
            target = folder/'recovered'
            if target.resolve()!=target or not shutil.rmtree.avoids_symlink_attacks:
                raise ValueError('unsafe-target')
            prepare_directories(target)
            shutil.rmtree(target)
        item.update(status='released',released=int(time.time()))
        item.pop('retry',None)
    except ValueError:
        item['status'] = 'review'
    except OSError:
        item['retry'] = now+1800


def compact(state):
    # Keep pending work even if many newer jobs complete. Full evidence lives in each archive.
    rows = state.get('temporary', [])
    released = {r['id']:r['released'] for r in rows if r['status']=='released'}
    for proof in state.get('drills',[]):
        if proof.get('resource') in released:
            proof['released'] = released[proof['resource']]
    done = [r for r in rows if r['status']=='released' and r['size']][:64]
    state['temporary'] = [r for r in rows if r['status']!='released' or r in done]
