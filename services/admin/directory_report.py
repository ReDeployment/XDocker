"""Check workspace conventions using a finished inventory. No cleanup authority here."""
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sqlite3

from directory_observations import Metadata, candidate_owners
import directory_rules as rules
from host_metrics import MAX_REPORT
from resource_leases import ledger_view
from directory_coverage import PROTECTED, INHERITED, PARTIAL_PARENT
from review_access import catalog
import powerx_evidence
from temporary_resources import grouped

ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error)
PENDING = ('verify', 'issue')
MAX_UNSEEN = 500


def area_of(path, data):
    build = data/'runtime'/('home-build-'+str(os.getuid()))
    if path.is_relative_to(build):
        return 'build'
    if path.is_relative_to(data/'backups/migrations'):
        return 'migrations'
    for scope in ('workspace', 'runtime', 'worktrees'):
        if path.is_relative_to(data/scope):
            return scope
    return None


def inspect(row, scope, info, owner, ready, data=Path('/data')):
    """An item can fail multiple independent checks. A path exception never waives registration."""
    name = Path(row['path']).name
    kind = row['kind']
    linked = bool(info.get('gitdir') and info.get('common')
                  and info['gitdir'] != info['common'])
    if linked or kind == 'tree':
        # The source catalog is the evidence of linkage, not a folder name.
        standard = linked and rules.standard_task_tree(row['path'], info['common'], data)
        yield 'tree', ('ok' if standard else 'issue') if linked else 'verify'
        if row['parent'] or scope in ('workspace','worktrees'):
            return
    if row['parent']:
        return
    if scope == 'build':
        standard = re.fullmatch(r'(?:job\.|artifacts-)[A-Za-z0-9_][A-Za-z0-9_.-]*', name)
        if not standard:
            yield 'layout', 'issue'
        if not ready or '登记与盘点身份不符，需重新核对' in row['risks']:
            yield 'registry', 'verify'
        else:
            yield 'registry', 'ok' if row.get('lease') else 'issue'
    elif scope == 'runtime':
        yield 'runtime', 'ok' if owner else 'verify'
    elif scope == 'workspace':
        # A name match alone does not prove the directory is disposable or even temporary.
        yield ('copy' if kind == 'copy' else 'output'), 'verify'


def compare(items, previous, at, warnings):
    """Compare like-for-like observations. Disappearance, identity changes and exceptions are not fixes."""
    changes = dict(new=0, ongoing=0, fixed=0, unseen=0)
    if not previous:
        return changes, []
    before = {item['key']: item for item in previous['items']}
    unresolved = {item['key']: item for item in previous.get('unseen', [])}
    for item in items:
        key = item['key']
        old = before.pop(key, None) or unresolved.pop(key, None)
        if item['status'] in PENDING:
            change = 'ongoing' if old and old['status'] in PENDING else 'new'
        elif (item['status'] == 'ok' and old and old['status'] in PENDING
              and not old.get('incomplete') and not item.get('incomplete')
              and not previous['partial'] and not warnings):
            change = 'fixed'
        else:
            continue
        item['change'] = change
        changes[change] += 1
    # These are historical facts only. Never offer actions on an old inventory ID.
    unseen = []
    for old in [*before.values(), *unresolved.values()]:
        if old['status'] not in PENDING or old.get('misses',0) >= rules.LIMIT-1:
            continue
        changes['unseen'] += 1
        if len(unseen) < MAX_UNSEEN:
            saved = {k:old[k] for k in ('key','path','area','rule','status')}
            saved.update(misses=old.get('misses',0)+1, since=old.get('since', at))
            unseen.append(saved)
    if changes['unseen'] > len(unseen):
        warnings.add('本轮未再观察的明细仅展示前 500 项，旧报告仍可查阅')
    return changes, unseen


def add_item(items, row, scope, rule, status, owner, hint, exceptions, counts):
    path = row['path']
    identity = rules.digest(row['identity'][:3])
    key = rules.digest([path, identity, row.get('historyId'), rule])
    incomplete = bool({'扫描不完整',PARTIAL_PARENT}.intersection(row.get('risks', [])))
    restricted = bool({PROTECTED,INHERITED}.intersection(row.get('risks', [])))
    entry = dict(key=key, identity=identity, path=path, area=scope, rule=rule, status=status)
    if incomplete:
        entry['incomplete'] = True
    if restricted:
        entry['restricted'] = True
    if row.get('id'):
        entry.update(item=row['id'], kind=row['kind'], nested=bool(row['parent']),
                     size=row['size'], origin=row.get('origin', ''))
        if counts[row['id']]:
            entry['children'] = counts[row['id']]
    if owner:
        entry.update(project=owner['id'], name=owner['name'])
    elif hint:
        entry['hint'] = hint
    if row.get('workspace') and row['workspace'] != '未分组':
        entry['workspace'] = row['workspace']
    if row.get('changedDuringScan'):
        entry.update(status='verify', changedDuringScan=True)
    elif status in PENDING and rule in rules.EXEMPTIBLE and not incomplete and not restricted:
        if key in exceptions:
            entry.update(status='exception', exception=exceptions[key])
        else:
            entry['canExcept'] = True
            entry['observation'] = rules.digest(row['identity'])
    items.append(entry)


def summarize(rows, items, metadata, projects):
    roots = [r for r in rows if not r['parent']]
    origins = Counter(r.get('origin') or 'unknown' for r in roots)
    outcomes = Counter(r['status'] for r in items)
    outcomes['ok'] += metadata.counts['archivesOK']
    return dict(outer=len(roots), nested=len(rows)-len(roots), size=sum(r['size'] for r in roots),
                owned=sum(r.get('project') in projects for r in roots),
                baseline=origins['baseline'], later=sum(origins[x] for x in ('job','event','scan')),
                origins=dict(origins), outcomes=dict(outcomes), archivesOK=metadata.counts['archivesOK'],
                probes=metadata.probes)


def prepare(state, scanner, result, source, extra, config, previous):
    at = result['at']
    scopes, checks = config['scopes'], config['checks']
    warnings = set(result['warnings'])
    if result.get('tracking',{}).get('gaps'):
        warnings.add('部分文件明细未能完整盘点')
    try:
        projects, index = catalog(state)
    except ERRORS:
        projects, index = {}, dict(directories={}, links={}, names={})
        warnings.add('项目登记不可用，不能确定责任项目')
    try:
        # All parent identities must be available for lease verification, even in a filtered report.
        rows = deepcopy(result['rows'])
        ready = ledger_view(state, rows, at).get('ready', False)
    except ERRORS:
        rows, ready = deepcopy(result['rows']), False
    if not ready and 'build' in scopes:
        warnings.add('资源登记不可用，构建目录待核实')
    grouped(rows, index)
    rows = [row for row in rows if area_of(Path(row['path']), scanner.data) in scopes]
    metadata = Metadata(scanner, scopes, checks, warnings)
    extras = metadata.collect()
    hints = candidate_owners(state, source, metadata, rows, index, projects)
    counts = Counter()
    parents = {r['id']:r['parent'] for r in rows}
    for row in rows:
        parent = row['parent']
        while parent:
            counts[parent] += 1
            parent = parents.get(parent)
    exceptions = {e['key']:e for e in config['exceptions'] if e['until'] > at}
    layout = powerx_evidence.registered_layout(index)
    folders = powerx_evidence.report_folders(state, index) if layout and layout.project in projects else {}
    items = []
    for row in rows:
        path = Path(row['path'])
        area = area_of(path, scanner.data)
        info = scanner.projects.get(row['path'], {})
        owner = projects.get(row['project'])
        hint = hints.get(path)
        if area == 'runtime' and powerx_evidence.report_component(folders, row, hint):
            owner = projects[layout.project]
            row['project'] = owner['id']  # local report copy only
        if hint:
            hint = dict(hint, name=projects[hint['project']]['name'])
        for rule, result_type in inspect(row, area, info, owner, ready, scanner.data):
            add_item(items, row, area, rule, result_type, owner, hint, exceptions, counts)
    supplement = [dict(path=str(p), identity=ident, parent='', id='', job=None)
                  for p, (_, _, ident) in extras.items()]
    grouped(supplement, index)
    for row in supplement:
        scope, rule, _ = extras[Path(row['path'])]
        status = {'source':'ok', 'archive':'issue', 'cache':'issue'}.get(rule, 'verify')
        add_item(items, row, scope, rule, status, projects.get(row['project']), None, exceptions, counts)
    if any(i.get('incomplete') for i in items):
        warnings.add('部分目录扫描不完整，占用仅供参考')
    roots = sorted((str(p),mode) for p,mode in extra.items())
    basis = rules.digest([rules.VERSION, str(scanner.data), os.getuid(), roots, scopes, checks])
    if not previous or previous['basis'] != basis:
        previous = None
    changes, unseen = compare(items, previous, at, warnings)
    return dict(at=at, revision=result['revision'], version=rules.VERSION, policy=config['revision'],
                basis=basis, sourceAt=result.get('sourceAt'), scopes=scopes, checks=checks, extra=roots,
                previousAt=previous['at'] if previous else None,
                directoryCheck={k:v for k,v in result.get('directoryCheck',{}).items()
                                if k in ('measured','protected','unknown','files','bytes','inherited','parentUnknown')},
                occupancy={k:v for k,v in result.get('occupancy',{}).items()
                           if k in ('at','direct','assisted','unknown','held','gone')},
                previousPartial=bool(previous and previous['partial']),
                totals=summarize(rows, items, metadata, projects), changes=changes,
                partial=bool(warnings), warnings=sorted(warnings), items=items, unseen=unseen)


def publish(state, scanner, result, source, extra):
    history = rules.index(state)
    if history and history[0]['revision'] == result['revision']:
        return
    settings = rules.policy(state)
    report = prepare(state, scanner, result, source, extra, settings, rules.snapshot(state, history))
    # Keep the last good index on overflow. Never silently drop issues.
    if len(json.dumps(report, ensure_ascii=False).encode()) > MAX_REPORT:
        raise ValueError('目录体检超过报告容量')
    rules.save_snapshot(state, report, history)
