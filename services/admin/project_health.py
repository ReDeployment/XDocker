"""Read-only projections for the project center. No probes, scans, job creation or mutations."""
from collections import defaultdict
from pathlib import Path
import re
import sqlite3
import time

import directory_rules
import powerx_evidence
from host_metrics import atomic_json, read_json
from native_services import fingerprint
from native_services import host_directory
import source_scope
from source_protection_api import project_rows
from temporary_resources import grouped, review_clues
from workstation import database, enabled


def location(row):
    raw = row.get('directory')
    if not raw:
        return dict(state='unset')
    path = Path(raw)
    resolved = host_directory(raw)
    if resolved is None:
        result = dict(state='unavailable')
        # A common older layout omitted X. Suggest an existing repository only.
        root = Path('/data/workspace')
        if path.is_relative_to(root) and '..' not in path.parts and path.parts[3:4] != ('X',):
            candidate = root / 'X' / path.relative_to(root)
            if host_directory(str(candidate)) == candidate and (candidate/'.git').exists():
                result['candidate'] = str(candidate)
        return result
    zone = next((z for z in ('workspace', 'runtime', 'worktrees', 'backups')
                 if resolved.is_relative_to('/data/'+z)), 'other')
    state = 'valid'
    if zone in ('worktrees', 'backups') or resolved.parent == Path('/data') or (
            zone == 'runtime' and re.match(r'^home-build-\d+$', resolved.parts[3])) or (
            row['delivery'] == 'source' and zone != 'workspace'):
        state = 'layout'
    elif path != resolved:
        state = 'alias'
    return dict(state=state, path=str(resolved), zone=zone)


CORE_REPO = '/data/workspace/X/PowerX/Core/PowerX'
STANDALONE = Path(__file__).resolve().parents[2]/'data/standalone'
RUNTIME = Path('/data/runtime')
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')


def linked_instance(runtime, deployment):
    """Accept only an existing direct child of the registered instances directory."""
    marker = runtime/'instance.path'
    try:
        if (host_directory(str(runtime)) != runtime or not marker.is_file()
                or marker.is_symlink() or marker.stat().st_size > 512):
            return
        with marker.open('rb') as f:
            raw = f.read(513)
        if len(raw) > 512:
            return
        value = raw.decode().strip()
        instance = Path(value)
        if (instance.parent == deployment/'instances' and SLUG.fullmatch(instance.name)
                and str(instance) == value and host_directory(value) == instance):
            return value
    except (OSError, ValueError, RuntimeError):
        return


def source_locations(projects, paths):
    """Keep observed links, known legacy names and suggested targets separate."""
    core_ids = {layout.project for layout in powerx_evidence.layouts()}
    core_count = sum(p['id'] in core_ids for p in projects)
    for project in projects:
        key = project['id']
        loc = paths[key]
        if project['delivery'] == 'source':
            loc['source'] = loc.get('path')
            continue
        deployment = Path(loc.get('path') or '')
        legacy = str(deployment) == powerx_evidence.CORE_DEPLOY
        if (project['delivery'] != 'image' or loc.get('state') != 'valid'
                or (not legacy and deployment.parent != STANDALONE)):
            continue
        if not SLUG.fullmatch(key) or deployment.name != key:
            loc['nameConflict'] = True
            continue
        # Only an explicit historical binding identifies a renamed product.
        # Never strip suffixes or guess an id from a host or display name.
        stable = 'powerx' if legacy else key
        runtime = RUNTIME/key
        instance = linked_instance(runtime, deployment)
        if stable == 'powerx' and instance:
            expected = key if legacy else 'default'
            try:
                unique = list((deployment/'instances').iterdir()) == [Path(instance)]
            except OSError:
                unique = False
            if Path(instance).name != expected or core_count != 1 or not unique:
                instance = None
        loc.update(runtime=str(runtime), linked=bool(instance), instance=instance)
        if legacy:
            target = deployment.parent/stable
            loc['naming'] = dict(project=stable, deployment=str(target),
                                 instance=str(target/'instances/default'), runtime=str(RUNTIME/stable))
        if stable == 'powerx':
            loc.update(integration='develop', expectedSource=CORE_REPO, taskRoot='/data/worktrees/PowerX')
            if (instance and host_directory(CORE_REPO) == Path(CORE_REPO) and (Path(CORE_REPO)/'.git').is_dir()):
                loc['source'] = CORE_REPO


def bind_inventory(backup, paths):
    """Only project exact roots and their Git siblings, never the host inventory."""
    rows = backup.pop('rows')
    by_common = defaultdict(list)
    for path, row in rows.items():
        if row.get('common') and row.get('branch'):
            by_common[row['common']].append(path)
    backup['projects'] = {}
    for key, loc in paths.items():
        path = loc.get('source') or loc.get('path')
        if not path or path not in rows or (loc.get('runtime') and not loc.get('source')):
            continue
        root = rows[path]
        info = {k: v for k, v in root.items() if k != 'common'}
        backup['projects'][key] = info
        common = root.get('common')
        if not isinstance(common, str) or not common.endswith('/.git') or path not in by_common[common]:
            continue
        loc['source'] = path
        trees = []
        for directory in by_common[common]:
            r = rows[directory]
            main = directory+'/.git' == common
            standard = directory_rules.standard_task_tree(directory, common)
            trees.append(dict(path=directory, main=main, standard=standard,
                              **{k: r.get(k) for k in ('upstreamAhead', 'upstreamBehind', 'staged', 'modified', 'new')},
                              **{k: r[k] for k in ('branch', 'head', 'ahead', 'changed', 'upstream',
                                                   'snapshots', 'off', 'incomplete')}))
        info['trees'] = sorted(trees, key=lambda t: (not t['main'], t['branch'] != 'develop', t['path']))


def scheduled(root, index, now, hints):
    """Same mapping as the task queue. Do not count by a similar directory or label."""
    if not enabled(root):
        return None
    totals = defaultdict(lambda: dict(total=0, active=0, failed=0, written=0, measured=0))
    names = defaultdict(set)
    for key, name in index['names'].items():
        names[name.casefold()].add(key)
    with database(root) as db:
        for row in db.execute("""SELECT project, count(*) AS total,
                sum(status IN ('running','waiting')) AS active, sum(status='failed') AS failed,
                sum(wr) AS written, count(wr) AS measured FROM jobs
                WHERE created BETWEEN ? AND ? GROUP BY project""", (now-86400, now)):
            key = index['links'].get(row['project'])
            label = row['project']
            if (not key and label and label not in index['ambiguous'] and
                    len(names.get(label.casefold(), ())) == 1):
                owner = next(iter(names[label.casefold()]))
                hints.setdefault(owner, []).append(dict(label=label, total=row['total']))
            if key in index['names']:
                for field in totals[key]:
                    totals[key][field] += row[field] or 0
    return dict(totals)


def protected(base, now):
    if not base.is_dir() or base.resolve() != base or base.stat().st_mode & 0o077:
        return None
    report = read_json(base/'report.json', 32*1024*1024)
    f = base/'scope.json'
    config = source_scope.checked(read_json(f)) if f.exists() or f.is_symlink() else source_scope.EMPTY
    disks = ('backup1', 'backup2')
    latest = {d: report['latest'].get(d) or {} for d in disks}
    # A drill must cover the exact disk and both halves of its latest snapshot.
    verified = {}
    for disk, rec in latest.items():
        pair = rec.get('snapshots') or {}
        if pair.get('source') and pair.get('private'):
            verified[disk] = max((d['at'] for d in report.get('drills', [])
                                  if d['disk'] == disk and d['snapshots'] == pair), default=None)
    rows = {}
    for row in project_rows(report, config):
        directory = row['dir']
        mode = row['policy']['mode']
        pairs = {}
        for disk, rec in latest.items():
            if (mode not in source_scope.OFF and directory in rec.get('paths', []) and
                    rec.get('scope_versions', {}).get(directory, '') == row['version']):
                pairs[disk] = rec['finished']
        rows[directory] = dict(mode=mode, snapshots=pairs, off=mode in source_scope.OFF,
                               verified={d: verified[d] for d in pairs if verified.get(d)},
                               **{k: row.get(k) for k in ('changed', 'ahead', 'remote', 'incomplete',
                                                         'common', 'branch', 'head', 'upstream',
                                                         'upstreamAhead', 'upstreamBehind', 'staged', 'modified', 'new')})
    return dict(rows=rows, scanned=report.get('scanned'), enabled=report['enabled'],
                current=0 <= now-report['heartbeat'] < 900,
                errors=[d for d in disks if report.get('errors', {}).get(d)],
                finished={d: record.get('finished') for d, record in latest.items()})


def directory_findings(root, index, projects):
    if not enabled(root):
        return None
    inventory = read_json(root/'temporary.json')
    view = directory_rules.view(root, inventory)
    if not view['current']:
        return None
    rows = inventory['rows']
    grouped(rows, index)
    members = index['org']['members']
    active = [dict(id=p['id'], group=members.get(p['id'], '_none')) for p in projects if p['enabled']]
    report = view['report']
    # An old path with a recycled inventory id must not be used as a hint.
    paths = {r['id']: r['path'] for r in rows}
    report['items'] = [i for i in report['items'] if i.get('item') and paths.get(i['item']) == i['path']]
    review_clues(rows, index, active, view)
    layout = powerx_evidence.registered_layout(index)
    adapter_id = layout.project if layout else None
    folders = powerx_evidence.report_folders(root, index) if any(
        p['id'] == adapter_id and p['enabled'] and p['delivery'] == 'image' for p in projects) else {}
    core_ids = {x.project for x in powerx_evidence.layouts()}
    runtime = {i['item']: i for i in report['items'] if i['rule'] == 'runtime'}
    pending = {i['item']: i['rule'] for i in report['items'] if i['status'] in ('issue', 'verify')}
    receipts = []
    found = defaultdict(lambda: dict(confirmed=0, possible=0, examples=[]))
    for row in rows:
        item = runtime.get(row['id'])
        if item and (item.get('project', adapter_id) == adapter_id
                     or item.get('project') in core_ids):
            component = powerx_evidence.report_component(folders, row, item.get('hint'))
            route = row['routing']
            if (component and item.get('project', adapter_id) == adapter_id
                    and not item.get('incomplete') and item['status'] in ('ok', 'verify')
                    and route['candidates'] == [adapter_id] and route['status'] != 'blocked'):
                receipts.append(dict(path=row['path'], component=component))
                if pending.get(row['id']) == 'runtime':
                    continue
            elif item['status'] == 'ok' and not row['project']:
                # A previously verified report folder can lose its live evidence.
                pending[row['id']] = 'runtime'
        if row['id'] not in pending:
            continue
        route = row['routing']
        for project in route['candidates']:
            assigned = route['status'] == 'assigned'
            found[project]['confirmed' if assigned else 'possible'] += 1
            examples = found[project]['examples']
            if len(examples) < 5:
                examples.append(dict(path=row['path'], rule=pending[row['id']], assigned=assigned))
    if receipts:
        found[adapter_id]['receipts'] = receipts
    return dict(rows=dict(found), at=report['at'])


def assessment(state, data):
    now = int(time.time())
    root = Path(state)/'workstation'
    projects = data['project_groups']
    index = data['identity']
    result = dict(at=now, paths={p['id']: location(p) for p in projects})
    source_locations(projects, result['paths'])
    result['hints'] = {}
    try:
        records = read_progress(Path(state)/'service-hub')
        result['progress'] = {p['id']: records.get(progress_key(p), []) for p in projects}
    except (ValueError, OSError):
        result['progress'] = None
    for name, read, args in (
            ('tasks', scheduled, (root, index, now, result['hints'])),
            ('directory', directory_findings, (root, index, projects)),
            ('backup', protected, (Path(state)/'source-protection', now))):
        try:
            result[name] = read(*args)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, RuntimeError):
            # An unavailable source must not turn everything green or break project editing.
            result[name] = None
    if result['backup']:
        bind_inventory(result['backup'], result['paths'])
    if result['tasks'] is None:
        result['hints'] = {}
    return result


# Human follow-up never changes findings or grants permission to modify any resource.
STAGES = ('sent', 'investigating', 'reported', 'keep', 'reviewed')


def progress_key(project):
    return fingerprint({k: project.get(k) for k in ('id', 'name', 'directory', 'revision')})


def read_progress(base):
    try:
        records = read_json(base/'project-followup.json')
    except FileNotFoundError:
        return {}
    if not isinstance(records, dict) or any(
            not isinstance(items, list) or not items or len(items) > 12 or
            any(not isinstance(i, dict) or set(i) != {'at', 'stage', 'number'} or
                i['stage'] not in STAGES or type(i['number']) is not int or type(i['at']) is not int
                for i in items) for items in records.values()):
        raise ValueError('invalid progress')
    return records


def update_progress(hub, identifier, body):
    if (not isinstance(body, dict) or set(body) != {'revision', 'stage', 'number'} or
            type(body['revision']) is not int or type(body['number']) is not int or
            body['stage'] not in STAGES):
        raise ValueError('invalid progress')
    with hub.locked():
        project = next((p for p in hub.listing()['project_groups'] if p['id'] == identifier), None)
        if not project or body['revision'] != project['revision']:
            raise ValueError('project changed')
        records = read_progress(hub.root)
        key = progress_key(project)
        previous = records.get(key, [])
        if (previous[0]['number'] if previous else 0) != body['number']:
            raise ValueError('progress changed')
        item = dict(stage=body['stage'], at=int(time.time()), number=body['number']+1)
        records[key] = [item, *previous[:11]]
        atomic_json(hub.root/'project-followup.json', records)
    return records[key]
