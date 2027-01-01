"""Read-only Docker observations. Labels are hints, never paths to open or control grants."""
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import time

from flask import jsonify

from artifact_registry import validate_root
from docker_api import DockerError
from powerx_evidence import registered_layout, verify_instance, live_snapshot
from project_health import protected
from project_identity import identities
from resource_leases import registry
from resource_monitor import report_read

UNAVAILABLE = (OSError, ValueError, RuntimeError, KeyError, AttributeError, TypeError, sqlite3.Error)
COMPOSE = 'com.docker.compose.'
GIB = 1024 ** 3


def memory(cid):
    if not re.fullmatch('[0-9a-f]{64}', cid):
        return None
    base = Path('/sys/fs/cgroup/system.slice') / ('docker-' + cid + '.scope')
    try:
        used = int((base/'memory.current').read_text())
        stats = dict(line.split() for line in (base/'memory.stat').read_text().splitlines())
        inactive = int(stats['inactive_file'])
        if 0 <= inactive <= used:
            return used - inactive
    except (OSError, KeyError, ValueError):
        return None


def capacity(reports):
    """Hypothetical additional budget, not admission or reservations."""
    try:
        report = report_read(reports)
        h = report['host']
        if not report['fresh'] or h['hostname'] != socket.gethostname() or h['cpu_percent'] is None:
            return None
        disk = shutil.disk_usage('/data')
        return dict(at=report['at'], cpu=h['cpu_logical'] * max(0, .8 - h['cpu_percent']/100),
                    ram=max(0, h['memory_available']/GIB - 16),
                    disk=max(0, (disk.free - disk.total*.2)/GIB))
    except UNAVAILABLE:
        return None


def sources(state, index):
    """Join only exact Git common roots. Keep scan age visible even for old records."""
    try:
        scan = protected(state/'source-protection', time.time())
        if not scan or not scan['scanned']:
            return {}, None
        trees = {}
        for path, row in scan['rows'].items():
            common = row.get('common') or ''
            if not common.endswith('/.git') or row.get('incomplete') or not row.get('branch'):
                continue
            owners = index['directories'].get(common[:-5])
            if owners:
                trees[path] = (owners, row['branch'])
        return trees, scan['scanned']
    except UNAVAILABLE:
        return {}, None


def releases(state, index):
    result = {}
    layout = registered_layout(index)
    if not layout:
        return result
    try:
        verify_instance(layout)
        with registry(state/'workstation') as db:
            clients = db.execute("""SELECT adapter,project,instance,component,root,dev,ino FROM artifact_clients
                WHERE adapter='core' AND project='PowerX' AND instance='dev'
                AND component IN ('backend','web-admin')""").fetchall()
    except UNAVAILABLE:
        return result
    for client in clients:
        component = client['component']
        mount = layout.runtime/'dev'/component
        if client['root'] != str(mount/'releases'):
            continue
        try:
            with live_snapshot(client) as (refs, slots):
                validate_root(client)
                slot = slots[refs['current']]
                if slot.get('branch') and slot.get('revision'):
                    result[layout.project, str(layout.config), component, str(mount)] = {
                        k: slot.get(k) for k in ('branch', 'revision', 'job_id', 'source_sha256')}
        except UNAVAILABLE:
            continue
    return result


def database(row, service, name):
    # Untagged images may only have a digest. Fall back to service, exposed port and name.
    image = row.get('Image', '').split('/')[-1].split(':')[0]
    ports = {p.get('PrivatePort') for p in row.get('Ports') or []}
    targets = {m.get('Destination') for m in row.get('Mounts') or []}
    if '/var/lib/postgresql/data' in targets and (5432 in ports or service in ('db', 'database')):
        return 'PostgreSQL'
    for text in (image, service, name):
        for pattern, kind in (('postgres(?:ql)?|pgvector', 'PostgreSQL'), ('redis|valkey', 'Redis / Valkey'),
                              ('mysql|mariadb', 'MySQL / MariaDB'), ('mongo(?:db)?', 'MongoDB')):
            if re.search(r'(?:^|[-_.])(?:'+pattern+r')(?:$|[-_.])', text, re.I):
                return kind
    if service in ('db', 'database', 'cache'):
        return {5432: 'PostgreSQL', 6379: 'Redis / Valkey', 3306: 'MySQL / MariaDB'}.get(
            next(iter(ports), None) if len(ports) == 1 else None, '类型待核实')
    return ''


def observe(rows, index, trees, versions):
    groups = {}
    for row in rows:
        labels = row.get('Labels') or {}
        cid = row['Id']
        name = (row.get('Names') or [cid[:12]])[0].lstrip('/')
        service = labels.get(COMPOSE+'service', '')
        project = labels.get(COMPOSE+'project', '')
        wd = labels.get(COMPOSE+'project.working_dir', '')
        key = (project, wd) if project and wd else (cid, '')
        if key not in groups:
            owners, tree = set(), ''
            path = Path(wd)
            if path.is_absolute() and '..' not in path.parts:
                for part in (path, *path.parents):
                    owners.update(index['directories'].get(str(part), []))
                    if str(part) in trees:
                        ids, branch = trees[str(part)]
                        owners.update(ids)
                        tree = tree or branch
            owner = next(iter(owners)) if len(owners) == 1 else ''
            groups[key] = dict(name=project if project and wd else name, project=owner, title=index['names'].get(owner, ''),
                               tree=tree if owner else '', conflict=len(owners) > 1, items=[])
        group = groups[key]
        mounts = row.get('Mounts') or []
        running = row['State'] == 'running'
        release = None
        for mount in mounts:
            if running and mount.get('Type') == 'bind' and mount.get('Destination') == '/opt/powerx-dev':
                release = versions.get((group['project'], wd, service, mount.get('Source')))
        ports = sorted({f"{p['PublicPort']} → {p['PrivatePort']}/{p['Type']}"
                        for p in row.get('Ports') or [] if p.get('PublicPort')})
        group['items'].append(dict(name=name, service=service, state=row['State'], release=release,
            memory=memory(cid) if running else None, db=database(row, service, name), ports=ports,
            networks=sorted(((row.get('NetworkSettings') or {}).get('Networks') or {}).keys()),
            mounts=[dict(kind=m.get('Type'), volume=m.get('Name') if m.get('Type') == 'volume' else '',
                         target=m.get('Destination')) for m in mounts]))
    return list(groups.values())


def register_inventory(app, state, engine):
    @app.get('/api/resources/environments')
    def environments():
        if not app.config['NATIVE_MODE']:
            return jsonify(error='请在服务器的原生控制台查看运行实例。'), 409
        try:
            rows = engine.request('GET', '/containers/json?all=true', timeout=4)
            if not isinstance(rows, list):
                raise ValueError()
            index = identities(app)
            trees, scanned = sources(Path(state), index)
            groups = observe(rows, index, trees, releases(Path(state), index))
        except UNAVAILABLE + (DockerError,):
            return jsonify(error='无法读取容器或项目登记，请检查服务后重试。'), 503
        return jsonify(groups=groups, scanned=scanned, registry=not index.get('unavailable'),
                       capacity=capacity(app.config['HOST_METRICS']), at=int(time.time()))
