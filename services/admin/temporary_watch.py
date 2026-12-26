"""Observe bounded lifecycle events in the existing native collector. Never execute cleanup here."""
import ctypes
import os
from pathlib import Path
import select
import stat
import struct
import sys
import time

from host_metrics import atomic_json, read_json
import temporary_tracking as tracking
from directory_coverage import boundary_stat, category, token
from temporary_scan import directory, discover, extra_mount, fingerprint, mountpoints
from temporary_scope import (candidate, configured, file_type, safe_name, safe_directory, STAGING, AVOID,
                             ARCHIVE_LEVELS, boundary_type, summary_group, summary_parent, visible_file)
from workstation import enabled
from workstation_paths import layout, load

CLOSE_WRITE, FROM, TO, CREATE, DELETE = 8, 64, 128, 256, 512
DELETE_SELF, MOVE_SELF, UNMOUNT, OVERFLOW, IGNORED = 1024, 2048, 8192, 16384, 32768
ISDIR, ONLYDIR = 0x40000000, 0x01000000
FORMAT = struct.Struct('iIII')
LIMIT = 4096
OUTPUT = (STAGING-{'logs'}) | {'video','report','media','results'}
OPAQUE = (AVOID - STAGING) | {'order','orders','payments','paid','billing','customer','customers','tenants','accounts'}
WATCHED = {'copy','job','artifact','tree'}
ATTRIB = 4
EVENTS = ATTRIB | CREATE | DELETE | CLOSE_WRITE | FROM | TO | MOVE_SELF | DELETE_SELF | ONLYDIR


class Observer:
    def __init__(self,state,data):
        self.state, self.data = state,data
        self.lib = ctypes.CDLL(None,use_errno=True)
        self.fd = self.lib.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(),'inotify_init1')
        self.roots, self.handles, self.gaps, self.pending = {}, {}, set(), []
        self.mounts, self.projects = set(), set()
        self.identities, self.touched = {}, {}
        self.omitted = {}
        self.periodic = set()
        self.start = int(time.time())
        self.rebuild, self.count, self.lost = False,0,0
        try:
            prior = read_json(state/'temporary-watch.json',65536)
            self.lost = prior.get('lost',0)
        except FileNotFoundError:
            pass
        except Exception:
            os.close(self.fd)
            raise

    def close(self):
        os.close(self.fd)

    def status(self,active=True):
        atomic_json(self.state/'temporary-watch.json',dict(at=int(time.time()),active=active,since=self.start,
            watched=len(self.handles),events=self.count,gaps=sorted(self.gaps),omitted=self.omitted,lost=self.lost,
            periodic=sorted(self.periodic)))

    def boundary(self,p):
        # Never escalate an inotify watch. The queued inventory checks this boundary separately.
        try:
            info = boundary_stat(p)
            if category(p,info,self.data) and len(self.periodic)<128:
                self.periodic.add(token(p,info))
                return True
        except OSError:
            pass
        return False

    def gap(self,reason,path=None):
        if path and len(self.omitted)<24:
            self.omitted[str(path)[:480]] = reason
        self.lost = int(time.time())
        self.gaps.add(reason)

    def attach(self,p,roles,parent='',depth=0,catch=False,verified=None):
        if (extra_mount(self.data,p,self.mounts)
                or not layout(self.data).scope(p) or '..' in p.parts or depth>4):
            return
        try:
            with directory(p) as fd:
                if len(self.handles)>=LIMIT and p not in self.roots:
                    self.gap('监听目录达到上限',p)
                    return
                wd = self.lib.inotify_add_watch(self.fd,os.fsencode('/proc/self/fd/'+str(fd)),EVENTS)
                if wd<0:
                    self.gap('部分目录无法注册监听',p)
                    return
                # An existing parent watch says nothing about permission changes, new mounts or
                # previously unreadable children. Rewalk its bounded output area once per refresh.
                old = self.handles.get(wd)
                if old and old[0]!=p:
                    self.detach(wd)
                elif old and (verified is None or wd in verified):
                    roles = old[1] | roles
                    if old[2] and (not parent or old[3]<depth):
                        parent,depth = old[2:]
                    if old[1:]==(roles,parent,depth):
                        return
                if verified is not None:
                    verified.add(wd)
                if parent and depth==0:
                    self.identities[parent] = (str(p),'-'.join(map(str,fingerprint(os.fstat(fd))[:3])))
                self.handles[wd] = (p,set(roles),parent,depth)
                self.roots[p] = wd
                if not roles.intersection({'root','output'}) or summary_parent(str(p)):
                    return
                # Only explicit output trees are followed. Do not recurse into source copies or caches.
                with os.scandir(fd) as children:
                    for i,child in enumerate(children):
                        if i>=12288:
                            self.gap('部分目录的即时核对超过上限',p)
                            break
                        if not safe_name(child.name) or child.name.lower() in OPAQUE:
                            continue
                        if child.is_dir(follow_symlinks=False):
                            if summary_group(child.name):
                                continue
                            if child.name=='logs' and depth==0:
                                self.attach(p/child.name,{'logs'},parent,depth+1,catch,verified)
                            elif child.name in OUTPUT or 'output' in roles:
                                self.attach(p/child.name,{'output'},parent,depth+1,catch,verified)
                        elif catch and child.is_file(follow_symlinks=False):
                            kind = file_type(child.name,'output' in roles)
                            if kind:
                                self.queue(p/child.name,kind,parent,True,0)
        except (NotADirectoryError,FileNotFoundError):
            pass
        except OSError as exc:
            if not (isinstance(exc, PermissionError) and self.boundary(p)):
                self.gap('部分目录无权监听',p)

    def refresh(self):
        warnings = set()
        self.rebuild = False
        self.gaps.clear()
        self.omitted.clear()
        self.periodic.clear()
        self.mounts = set(mountpoints())
        try:
            source = read_json(self.state.parent/'source-protection/report.json',32*1024*1024)
            projects = {p['dir']:p for p in source['projects']}
        except tracking.ERRORS:
            projects = {}
            warnings.add('源码范围尚未加载')
        try:
            extra = configured(self.state,self.data)
        except tracking.ERRORS:
            extra = {}
            warnings.add('自定义范围尚未加载')
        self.projects = {Path(k) for k,v in projects.items() if v.get('category')=='project'}
        plan = {}
        found = discover(self.data,projects,warnings,plan,extra,self.mounts,self)
        self.gaps.update(warnings)
        verified = set()
        for p,roles in plan.items():
            self.attach(p,roles,verified=verified)
        for p,kind in found.items():
            if kind not in WATCHED:
                continue
            self.attach(p,{'output' if p.name in OUTPUT else 'root'},tracking.path_id(p),verified=verified)
        # A descendant can become unreadable while its root is still authorized.
        for wd in set(self.handles)-verified:
            self.lib.inotify_rm_watch(self.fd,wd)
            self.detach(wd)

    def detach(self,wd):
        entry = self.handles.pop(wd,None)
        if entry and self.roots.get(entry[0])==wd:
            self.roots.pop(entry[0],None)
            if not entry[3]:
                self.identities.pop(entry[2],None)

    def queue(self,path,kind,parent,file,mask):
        if file and not visible_file(path):
            return
        if len(self.pending)>=4096:
            self.gap('变更密集，部分事件待盘点补查')
            return
        ident = size = None
        if not mask & (FROM|DELETE):
            try:
                with directory(path.parent) as fd:
                    info = os.stat(path.name,dir_fd=fd,follow_symlinks=False)
                if not (stat.S_ISREG(info.st_mode) if file else stat.S_ISDIR(info.st_mode)):
                    return
                ident = fingerprint(info)
                size = info.st_blocks*512 if file else None
            except FileNotFoundError:
                # Preserve a create+delete pair even for a job shorter than the observer tick.
                if not mask & (TO|CREATE):
                    return
            except OSError:
                self.gap('部分变更无法核对身份')
                return
        self.pending.append((str(path),kind,parent,file,mask,ident,size,time.time_ns(),self.identities.get(parent)))

    def event(self,wd,mask,name):
        if mask & OVERFLOW:
            self.gap('系统事件队列溢出，请重新盘点')
            self.rebuild = True
        if wd not in self.handles:
            return
        if mask & (UNMOUNT|IGNORED|MOVE_SELF|DELETE_SELF):
            p,roles,parent,depth = self.handles[wd]
            if mask & (UNMOUNT|MOVE_SELF):
                self.rebuild = True
            if mask & MOVE_SELF:
                # inotify follows an inode across a move. Drop the unbound kernel watch too.
                self.lib.inotify_rm_watch(self.fd,wd)
            self.detach(wd)
            if mask & MOVE_SELF:
                for child,(folder,*_) in list(self.handles.items()):
                    if p in folder.parents:
                        self.lib.inotify_rm_watch(self.fd,child)
                        self.detach(child)
                # A preceding MOVED_TO may already have associated the new, in-scope path.
                self.attach(p,roles,parent,depth,catch=True)
            return
        p,roles,parent,depth = self.handles[wd]
        # Even an excluded filename can invalidate a directory preview. Store no name for this signal.
        if parent in self.identities:
            self.touched[self.identities[parent]] = time.time_ns()
        if not (safe_directory(name) if mask & ISDIR else safe_name(name)):
            if name=='.runtime' and mask & ISDIR:
                self.rebuild = True
            return
        path = p/name
        if mask & ISDIR:
            if mask & (FROM|DELETE) and path in self.roots:
                # Nested output folders have no inventory row of their own. Close the records
                # under the old prefix when their parent moves, before observing the new one.
                self.queue(path,'',parent,False,mask)
                return
            if roles & ARCHIVE_LEVELS:
                if mask & (CREATE|TO) and 'recovery' not in roles:
                    self.rebuild = True
                return
            if mask & (CREATE|TO) and name=='logs' and depth==0 and 'root' in roles:
                self.attach(path,{'logs'},parent,depth+1,True)
            if mask & (CREATE|TO) and name.lower() not in OPAQUE and not summary_group(name) and (
                    'output' in roles or 'root' in roles and name in OUTPUT):
                self.attach(path,{'output'},parent,depth+1,True)
            boundaries = roles-{'output','root','logs'}
            if not boundaries or not mask & (CREATE|TO|FROM|DELETE):
                return
            choices = sorted(k for mode in boundaries if (k:=candidate(name,mode)))
            if not choices or path in self.projects:
                if mask & (CREATE|TO) and name.lower() not in OPAQUE:
                    self.rebuild = True
                return
            kind = choices[0]
            self.queue(path,kind,'',False,mask)
            if mask & (CREATE|TO) and kind in WATCHED:
                self.attach(path,{'output' if name in OUTPUT else 'root'},tracking.path_id(path),catch=True)
        else:
            kind = boundary_type(name,roles)
            if kind:
                self.queue(path,kind,parent,True,mask)

    def flush(self):
        if not self.pending and not self.touched:
            return
        with tracking.index(self.state,write=True) as db:
            for path,kind,parent,file,mask,ident,size,at,anchor in self.pending:
                if mask & (FROM|DELETE):
                    tracking.ended(db,path,at,'moved' if mask & FROM else 'missing')
                    if not file:
                        # Trigger on an exact directory boundary, not a LIKE expression on user names.
                        db.execute("""UPDATE seen SET result='parent',ended=? WHERE ended IS NULL
                                      AND last<=? AND path>=? AND path<?""",(at,at,path+'/',path+'0'))
                else:
                    owner = tracking.current(db,anchor[0]) if anchor else None
                    if not owner or owner['identity']!=anchor[1] or owner['first']>at:
                        owner = {}
                    tracking.observe(db,path,kind,ident,size,at,'event',parent=parent,
                                     job=owner['job'] if owner else '',project=owner['project'] if owner else '',
                                     file=file,birth=bool(mask & (CREATE|TO)))
            for (path,token),at in self.touched.items():
                db.execute("""UPDATE seen SET last=? WHERE path=? AND identity=? AND file=0 AND ended IS NULL
                              AND last<?""",(at,path,token,at))
        self.count += len(self.pending)
        self.pending.clear()
        self.touched.clear()

    def poll(self,timeout):
        if not select.select([self.fd],[],[],timeout)[0]:
            return
        # Combine bursts into one SQLite transaction without sleeping before the first watch is attached.
        until = time.monotonic()+min(timeout,.20)
        for _ in range(16):
            try:
                raw = os.read(self.fd,65536)
            except BlockingIOError:
                remain = until-time.monotonic()
                if remain>0 and select.select([self.fd],[],[],remain)[0]:
                    continue
                break
            offset = 0
            while offset<len(raw):
                wd,mask,_,length = FORMAT.unpack_from(raw,offset)
                offset += FORMAT.size
                name = os.fsdecode(raw[offset:offset+length].split(b'\0')[0])
                offset += length
                self.event(wd,mask,name)
        self.flush()


def watch(state,stopping,data=None):
    """Run inside --collect. A disabled workstation never creates a watcher or an index."""
    while not stopping.is_set():
        if not enabled(state):
            stopping.wait(10)
            continue
        observer = None
        try:
            tracking.start(state)
            active = data or load(state)
            observer = Observer(state,active)
            refresh = heartbeat = 0
            while not stopping.is_set() and enabled(state):
                if data is None and active != load(state):
                    break
                now = time.monotonic()
                if now>=refresh or observer.rebuild and now>=refresh-110:
                    observer.refresh()
                    refresh, heartbeat = now+120,0
                if now>=heartbeat:
                    observer.status()
                    heartbeat = now+40
                observer.poll(1)
            observer.flush()
            observer.status(False)
        except Exception as exc:
            print('XD_TEMPORARY_WATCH_FAILED',type(exc).__name__,file=sys.stderr,flush=True)
            try:
                atomic_json(state/'temporary-watch.json',dict(at=int(time.time()),active=False,
                    lost=int(time.time()),gaps=['实时追踪中断，保留上次盘点，稍后重试']))
            except OSError:
                pass
            stopping.wait(30)
        finally:
            if observer:
                observer.close()
