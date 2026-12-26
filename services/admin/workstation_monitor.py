"""One lightweight Linux sampler inside the existing native collector."""
from collections import deque
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

from workstation_paths import load
from workstation import CGROOT, database, enabled, policy, reap, warnings


def device(name):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
        raise ValueError
    for line in Path('/proc/diskstats').read_text().splitlines():
        v = line.split()
        if v[2] == name:
            return (v[0]+':'+v[1], int(v[5])*512, int(v[9])*512,
                    int(v[3])+int(v[7]), int(v[6])+int(v[10]))
    raise ValueError('device unavailable')


def interval(old, new):
    if not old or old[0] != new[0] or any(b<a for a,b in zip(old[1:],new[1:])):
        return 0,0,0,False
    rd,wr,ops,ms = (b-a for a,b in zip(old[1:],new[1:]))
    return rd,wr,round(ms/ops,3) if ops else 0,True


def pressure():
    line = next(x for x in Path('/proc/pressure/io').read_text().splitlines() if x.startswith('full '))
    return float(dict(x.split('=') for x in line.split()[1:])['avg60'])


def paths(state):
    try:
        projects = json.loads((state/'source-protection/report.json').read_bytes())['projects']
        return {x['dir']:Path(x['dir']).name[:80] for x in projects}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def process_rows(roots, scopes, coverage):
    ticks, page = os.sysconf('SC_CLK_TCK'), os.sysconf('SC_PAGE_SIZE')
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        coverage['total'] += 1
        d = Path('/proc')/pid
        try:
            # Unprivileged collectors deliberately skip inaccessible processes.
            data = (d/'io').read_text()
            if not data:
                continue
            counts = dict(x.split(': ') for x in data.splitlines())
            st = (d/'stat').read_text(errors='replace').rsplit(')',1)[1].split()
            actor = Path(os.readlink(d/'exe')).name[:48]+' · '+pid
            group = (d/'cgroup').read_text().strip().split('::')[-1]
            project = scopes.get(group)
            if not project:
                cwd = Path(os.readlink(d/'cwd'))
                project = next((roots[str(p)] for p in (cwd,*cwd.parents) if str(p) in roots),'未归属')
            coverage['visible'] += 1
            yield ('process',pid,st[19]), (project,actor,int(counts['read_bytes']),int(counts['write_bytes']),
                                           (int(st[11])+int(st[12]))/ticks,int(st[21])*page)
        except (OSError,ValueError,IndexError,KeyError):
            continue


def containers():
    from docker_api import Docker, DockerError
    try:
        rows = Docker().request('GET','/containers/json',timeout=2)
        return {x['Id']:((x.get('Labels') or {}).get('com.docker.compose.project') or 'Docker',
                         x['Names'][0].lstrip('/')) for x in rows if x.get('Names')}
    except (OSError,ValueError,DockerError,KeyError):
        return {}


def service_rows(disk, names, coverage):
    for d in (CGROOT/'system.slice').iterdir():
        if not d.name.endswith(('.service','.scope')):
            continue
        try:
            inode = d.stat().st_ino
            project,actor = names.get(d.name[7:-6], ('系统服务',d.name))
            # Use the physical device only, never add the LVM layer.
            io = next((x for x in (d/'io.stat').read_text().splitlines() if x.startswith(disk+' ')), '')
            rw = dict(x.split('=') for x in io.split()[1:])
            cpu = dict(x.split() for x in (d/'cpu.stat').read_text().splitlines())
            mem = int((d/'memory.current').read_text())
            coverage['services'] += 1
            yield ('service',d.name,inode),(project[:80],actor[:80],int(rw.get('rbytes',0)),
                    int(rw.get('wbytes',0)),int(cpu['usage_usec'])/1e6,mem)
        except (OSError,ValueError,KeyError):
            continue


class Monitor:
    def __init__(self, root, docker=True):
        self.root, self.docker = root, docker
        self.boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        self.device = (root/'enabled').read_text().strip()
        self.layout = load(root)
        if self.device == 'auto':
            volume = self.layout.build.stat().st_dev
            node = Path('/sys/dev/block')/f'{os.major(volume)}:{os.minor(volume)}'
            self.device = node.resolve(strict=True).name
        self.disk = self.cpu = None
        self.at = self.minute = self.maintenance = 0
        self.delays = deque(maxlen=3)
        self.last, self.totals, self.names, self.roots = {}, {}, {}, {}
        self.alerts = []
        with database(root,init=True):
            pass

    def collect(self):
        now = int(time.time())
        minute = now//60*60
        disk = device(self.device)
        mem = {x.split(':')[0]:int(x.split()[1])*1024 for x in Path('/proc/meminfo').read_text().splitlines()}
        with open('/proc/stat') as f:
            ticks = list(map(int,f.readline().split()[1:9]))
        cpu = (sum(ticks),ticks[3]+ticks[4])
        pct = 0
        if not 0 < now-self.at <= 30:
            self.delays.clear()
            self.disk = self.cpu = None
            self.last.clear()
        if self.cpu and cpu[0] > self.cpu[0]:
            pct = round(100*(1-(cpu[1]-self.cpu[1])/(cpu[0]-self.cpu[0])),1)
        rd,wr,delay,ready = interval(self.disk,disk)
        if not ready:
            self.delays.clear()
        else:
            self.delays.append(delay)
        disks = {}
        env = load(self.root)
        seen = set()
        for folder in (env.build,env.runtime,env.workspace,env.worktrees,env.backups,env.migrations,env.root,Path('/')):
            if not folder.is_dir() or folder.stat().st_dev in seen:
                continue
            seen.add(folder.stat().st_dev)
            path = str(folder)
            usage = shutil.disk_usage(path)
            disks[path] = round(100*usage.used/(usage.used+usage.free),1)
        sample = dict(at=now, boot=self.boot, ready=ready, device=self.device, free=mem['MemAvailable'], cpu=pct,
                      dirty=mem['Dirty']+mem['Writeback'], disks=disks, psi=pressure(), latency=delay,
                      rd=rd,wr=wr,seconds=now-self.at if ready else 0,
                      sustained=min(self.delays) if len(self.delays)==3 else 0)
        if minute != self.minute:
            self.names = containers() if self.docker else {}
            self.roots = paths(self.root.parent)
        with database(self.root) as db:
            scopes = dict(db.execute("SELECT scope,project FROM jobs WHERE status='running' AND scope!=''"))
        coverage = sample['coverage'] = dict(visible=0,total=0,services=0)
        rows = dict(process_rows(self.roots,scopes,coverage))
        rows.update(service_rows(disk[0],self.names,coverage))
        for key, (project,actor,r,w,c,m) in rows.items():
            old = self.last.get(key)
            if not old:
                continue
            dr,dw,dc = max(0,r-old[2]),max(0,w-old[3]),max(0,c-old[4])
            if not (dr or dw or dc):
                continue
            total = self.totals.setdefault((key[0],project,actor),[0,0,0,0])
            total[0]+=dr
            total[1]+=dw
            total[2]+=dc
            total[3]=max(m,total[3])
        self.last, self.at, self.disk, self.cpu = rows,now,disk,cpu
        with database(self.root,write=True) as db:
            reap(db,now)
            db.execute('INSERT OR REPLACE INTO samples VALUES(?,?)',(now,json.dumps(sample)))
            if minute != self.minute and self.totals:
                db.executemany('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                               ((self.minute,*k,*v) for k,v in self.totals.items()))
            if now-self.maintenance >= 3600:
                db.execute('DELETE FROM usage WHERE at<?',(now-604800,))
                db.execute('DELETE FROM samples WHERE at<?',(now-604800,))
                db.execute('DELETE FROM jobs WHERE ended<?',(now-604800,))
                # Bound active pages even during churn. SQLite reuses freed pages.
                if db.execute('PRAGMA page_count').fetchone()[0]*db.execute('PRAGMA page_size').fetchone()[0] > 192*1024**2:
                    db.execute('DELETE FROM usage WHERE rowid <= (SELECT rowid FROM usage ORDER BY rowid DESC LIMIT 1 OFFSET 900000)')
                self.maintenance = now
            alerts = warnings(sample,policy(db),now)
        if alerts != self.alerts:
            print('XD_WORKSTATION', ' / '.join(alerts) or '恢复正常', file=sys.stderr,flush=True)
            self.alerts = alerts
        if minute != self.minute:
            self.minute = minute
            self.totals.clear()


def watch(root, stopping, docker):
    sampler = None
    while not stopping.is_set():
        try:
            if enabled(root):
                if sampler is None or sampler.layout != load(root):
                    sampler = Monitor(root,docker)
                sampler.collect()
                try:
                    from resource_leases import reconcile
                    reconcile(root)
                except Exception as exc:
                    print('XD_RESOURCE_RECONCILE_FAILED', type(exc).__name__, file=sys.stderr, flush=True)
            else:
                sampler = None
        except Exception as exc:
            print('XD_WORKSTATION_COLLECTION_FAILED',type(exc).__name__,file=sys.stderr,flush=True)
            sampler = None
        stopping.wait(10)
