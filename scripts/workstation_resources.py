"""Best-effort bridge for running tools which already write receipts or hold build locks."""
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys

from build_config import locations, NODE_CONFIG
from resource_leases import register, confirm_absent
from temporary_scan import directory, receipt
from workstation import CGROOT

ERRORS = (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, TypeError)


def locked_files(scope):
    """Check only buildjob's inherited lease and the Core guard's lock descriptor."""
    members = (CGROOT/scope.lstrip('/')/'cgroup.procs').read_text().split()
    for pid in members[:128]:
        d = Path('/proc')/pid
        try:
            if d.stat().st_uid != os.getuid() or (d/'cgroup').read_text().strip().split('::')[-1] != scope:
                continue
        except OSError:
            continue
        for fd in ('3', '9'):
            try:
                link = d/'fd'/fd
                before = link.stat()
                info = (d/'fdinfo'/fd).read_text()
                if not re.search(r'^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+(READ|WRITE)\s', info, re.M):
                    continue
                target = Path(os.readlink(link))
                if os.path.samestat(before, link.stat()) and (d/'cgroup').read_text().strip().split('::')[-1] == scope:
                    yield target, before
            except OSError:
                continue


class Observer:
    """Observe only new top-level entries. Holding a reference is never deletion authority."""
    def __init__(self, state, base, scope, key, project, snapshot):
        self.state, self.base, self.scope = state, base, scope
        self.key, self.project = key, project
        self.seen = {}  # path -> (resource id, directory identity, receipt version)
        self.caches = set()
        self.framework = set()
        self.snapshot = snapshot
        self.initial = set() if snapshot else self.names()
        self.warned = False

    def names(self):
        with directory(self.base) as fd:
            return {name for name in os.listdir(fd) if re.fullmatch(r'(job\.|artifacts-)[\w-]+', name)}

    def warn(self):
        if not self.warned:
            self.warned = True
            print('[XDocker] 部分项目资源无法核实，需复核登记', file=sys.stderr, flush=True)

    def observe_path(self, path):
        kind = 'job' if path.name.startswith('job.') else 'artifact'
        name = '.home-task.json' if kind == 'job' else '.xdocker-receipt.json'
        with directory(path) as fd:
            st = os.fstat(fd)
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                return
            marker = os.stat(name, dir_fd=fd, follow_symlinks=False)
            version = (marker.st_ino, marker.st_mtime_ns)
            previous = self.seen.get(path)
            if previous and os.path.samestat(st, previous[1]) and version == previous[2]:
                return
            owner, _ = receipt(fd, path, {self.key: dict(project=self.project)}, framework=self.framework)
            if not owner:
                return
        rid = register(self.state, self.base, kind, path, runner_key=self.key)
        self.seen[path] = rid, st, version

    def collect(self, final=False):
        if not self.snapshot:
            names = self.names()
            for path, (rid, _, _) in list(self.seen.items()):
                if path.name.startswith('job.') and path.name not in names:
                    if confirm_absent(self.state, self.base, self.key, path, rid):
                        del self.seen[path]
                        self.framework.discard(path)
            for name in sorted(names-self.initial)[:64]:
                try:
                    self.observe_path(self.base/name)
                except FileNotFoundError:
                    continue
                except ERRORS:
                    self.warn()
        if final:
            return
        for path, st in locked_files(self.scope):
            if (path == self.base/'powerx-core/build.lock' and stat.S_ISREG(st.st_mode)
                    and st.st_uid == os.getuid() and os.path.samestat(st, path.lstat())):
                cache = path.parent/'go-cache'
            elif path in self.framework and path in self.seen and os.path.samestat(st, self.seen[path][1]):
                # buildjob.Attach passes the locked job directory to native children.
                cache = self.base/'go-cache'
            else:
                continue
            if cache not in self.caches:
                try:
                    register(self.state, self.base, 'cache', cache, runner_key=self.key)
                except FileNotFoundError:
                    continue
                self.caches.add(cache)


def observe(state, scope, key, project, snapshot):
    try:
        configured, base = locations(NODE_CONFIG)
        if configured == state:
            return Observer(state, base, scope, key, project, snapshot)
    except FileNotFoundError:
        pass  # A scheduler without a build node has no trusted runtime root.
    except ERRORS:
        print('[XDocker] 无法读取构建节点，未启用回执核对', file=sys.stderr, flush=True)
    return None


def wait(child, observer):
    if observer is None:
        return child.wait()
    timeout = 0.2
    while True:
        try:
            code = child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            code = None
            timeout = 1
        try:
            observer.collect(final=code is not None)
        except ERRORS:
            observer.warn()
        if code is not None:
            return code
