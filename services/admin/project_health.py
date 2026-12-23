"""Read-only projections for the project center. No probes, scans, job creation or mutations."""
from collections import defaultdict
from pathlib import Path
import re
import sqlite3
import time

import directory_rules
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


def scheduled(root, index, now):
    """Same mapping as the task queue. Do not count by a similar directory or label."""
    if not enabled(root):
        return None
    totals = defaultdict(lambda: dict(total=0, active=0, failed=0, written=0, measured=0))
    with database(root) as db:
        for row in db.execute("""SELECT project, count(*) AS total,
                sum(status IN ('running','waiting')) AS active, sum(status='failed') AS failed,
                sum(wr) AS written, count(wr) AS measured FROM jobs
                WHERE created BETWEEN ? AND ? GROUP BY project""", (now-86400, now)):
            key = index['links'].get(row['project'])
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
                               **{k: row.get(k) for k in ('changed', 'ahead', 'remote', 'incomplete')})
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
    pending = {i['item'] for i in report['items'] if i['status'] in ('issue', 'verify')}
    found = defaultdict(lambda: dict(confirmed=0, possible=0))
    for row in rows:
        if row['id'] not in pending:
            continue
        route = row['routing']
        for project in route['candidates']:
            found[project]['confirmed' if route['status'] == 'assigned' else 'possible'] += 1
    return dict(rows=dict(found), at=report['at'])


def assessment(state, data):
    now = int(time.time())
    root = Path(state)/'workstation'
    projects = data['project_groups']
    index = data['identity']
    result = dict(at=now, paths={p['id']: location(p) for p in projects})
    try:
        records = read_progress(Path(state)/'service-hub')
        result['progress'] = {p['id']: records.get(progress_key(p), []) for p in projects}
    except (ValueError, OSError):
        result['progress'] = None
    for name, read, args in (
            ('tasks', scheduled, (root, index, now)),
            ('directory', directory_findings, (root, index, projects)),
            ('backup', protected, (Path(state)/'source-protection', now))):
        try:
            result[name] = read(*args)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, RuntimeError):
            # An unavailable source must not turn everything green or break project editing.
            result[name] = None
    if result['backup']:
        # Only disclose summaries for exact registered paths. Never include the inventory itself.
        rows = result['backup'].pop('rows')
        result['backup']['projects'] = {k: rows[r['path']] for k, r in result['paths'].items()
                                        if r.get('path') in rows}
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
