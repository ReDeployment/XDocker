"""Primary project groups. Website entry ownership remains in project_entries."""
from collections import defaultdict
from configparser import RawConfigParser, Error as ConfigError
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
import uuid

from registry_store import RegistryStore, RegistryError

KEY = 'workstation:project-groups'
SIGNALS = ('repository', 'directory', 'workspace', 'identifier', 'service')
UNASSIGNED = '_none'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read_groups(db, index):
    row = db.execute('SELECT value FROM registry_meta WHERE name=?', (KEY,)).fetchone()
    data = json.loads(row[0]) if row else dict(groups={}, members={}, tags={}, signals=list(SIGNALS), ignored=[])
    if (not isinstance(data, dict) or
            not all(isinstance(data.get(k), dict) for k in ('groups', 'members', 'tags')) or
            not all(isinstance(data.get(k), list) for k in ('signals', 'ignored')) or
            any(k not in data['groups'] for k in data['members'].values())):
        raise RegistryError('项目组配置无效')
    return dict(**data, revision=digest([data, index['revision']]))


def group_policy(state, project):
    """Read the same registry as the console without initializing or migrating it."""
    from project_identity import directory_index
    path = Path(state).parent/'registry.sqlite3'
    if not path.exists():
        return None  # Standalone build nodes without a native console.
    if path.is_symlink():
        raise ValueError('项目登记路径无效')
    with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        index = directory_index(RegistryStore, db)
        org = read_groups(db, index)
        owner = org['members'].get(index['links'].get(project))
        return org['groups'].get(owner)


def repository_key(directory):
    """Compare local origin metadata only. Never emit the URL, credentials or path."""
    try:
        git = directory/'.git'
        if git.is_symlink():
            return None
        if git.is_file() and git.stat().st_size <= 4096:
            pointer = git.read_text().strip()
            if not pointer.startswith('gitdir: '):
                return None
            target = (directory/pointer[8:]).resolve(strict=True)
            if target.parent.name != 'worktrees' or target.parent.parent.name != '.git':
                return None
            backlink = target/'gitdir'
            if (backlink.is_symlink() or not backlink.is_file() or backlink.stat().st_size > 4096
                    or backlink.read_text().strip() != str(git)):
                return None
            git = target.parent.parent
        config = git/'config'
        if config.is_symlink() or not config.is_file() or config.stat().st_size > 262144:
            return None
        parser = RawConfigParser(strict=False)
        parser.read_string(config.read_text())
        url = parser.get('remote "origin"', 'url').strip().strip('"')
        if '://' not in url:
            match = re.fullmatch(r'(?:[^/@]+@)?([^/:]+):(.+)', url)
            if not match:
                return None
            url = 'ssh://'+match[1]+'/'+match[2]
        parsed = urlsplit(url)
        if parsed.scheme not in ('https', 'http', 'ssh', 'git') or not parsed.hostname:
            return None
        path = parsed.path.strip('/').removesuffix('.git')
        port = parsed.port if parsed.port not in (None, 22, 80, 443, 9418) else None
        return digest([parsed.hostname, port, path]) if path else None
    except (ConfigError, ValueError, OSError, RuntimeError):
        return None


def suggestions(index, rows):
    org = index['org']
    buckets = defaultdict(set)
    origins = {}
    def add(signal, key, project):
        if key and signal in org['signals']:
            buckets[signal, key].add(project)

    for row in rows:
        owner = index['links'][row['id']]
        add('service', row['monitor'], owner)
        labels = [row['id']]
        if row['directory']:
            directory = Path(row['directory'])
            add('directory', str(directory), owner)
            if 'repository' in org['signals']:
                if directory not in origins:
                    origins[directory] = repository_key(directory)
                add('repository', origins[directory], owner)
            for parent in directory.parents:
                if parent.name.lower().endswith('workspace') and parent.name.lower() != 'workspace':
                    add('workspace', str(parent), owner)
                    break
            plugin = re.fullmatch(r'com\.powerx\.plugins?\.(.+)', directory.name)
            if plugin:
                labels.append(plugin[1])
        for label in labels:
            base = re.sub(r'[-_.](?:web|api|admin|backend|frontend|app|server|ui|worker|core)$', '', label.lower())
            add('identifier', base, owner)
            prefix = re.split('[-_.]', base)[0]
            if len(prefix) >= 4 and prefix not in ('home', 'prod', 'test', 'demo'):
                add('identifier', prefix, owner)

    matches = defaultdict(set)
    for (signal, _), ids in buckets.items():
        if len(ids) >= 2:
            matches[tuple(sorted(ids))].add(signal)
    result = []
    for ids, reasons in matches.items():
        unassigned = [p for p in ids if p not in org['members']]
        if not unassigned:
            continue
        existing = {org['members'][p] for p in ids if p in org['members']}
        key = digest([ids, sorted(reasons), unassigned, sorted(existing)])
        if key not in org['ignored']:
            result.append(dict(key=key, projects=ids, candidates=unassigned, reasons=sorted(reasons),
                               target=next(iter(existing)) if len(existing) == 1 else ''))
    return sorted(result, key=lambda r: (-len(r['reasons']), r['projects']))


def clean_text(value, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or not value.isprintable():
        raise ValueError('请检查名称或标签内容与长度')
    return value.strip()


def update_groups(store, body):
    from project_identity import directory_index
    from build_config import validate_rule
    fields = {'save': {'id','name','projects'}, 'assign': {'id','projects'}, 'delete': {'id'},
              'tags': {'project','tags'}, 'signals': {'signals'}, 'ignore': {'key'},
              'restore': set(), 'policy': {'id','rule'}}
    action = body.get('action') if isinstance(body, dict) else None
    if not isinstance(action, str) or action not in fields or set(body) != fields[action] | {'revision','action'}:
        raise ValueError('请检查项目组操作与参数')
    with store.connection(write=True) as db:
        index = directory_index(store, db)
        org = read_groups(db, index)
        if org.pop('revision') != body['revision']:
            raise ValueError('项目登记或分组已变化，请刷新后重新核对')
        groups, members = org['groups'], org['members']
        key = body.get('id', '')
        if not isinstance(key, str) or (key and key not in groups):
            raise ValueError('项目组不存在')
        if action in ('save', 'assign'):
            ids = body['projects']
            if (not isinstance(ids, list) or len(ids)>100 or (action=='assign' and not ids) or
                    any(not isinstance(p,str) or p not in index['names'] for p in ids) or len(ids)!=len(set(ids))):
                raise ValueError('请核对所选项目')
            if action == 'save':
                name = clean_text(body['name'], 48)
                if any(g['name'].casefold()==name.casefold() for k,g in groups.items() if k!=key):
                    raise ValueError('已有同名项目组')
                if not key:
                    if len(groups)>=100:
                        raise ValueError('项目组已达 100 个')
                    key = uuid.uuid4().hex
                    groups[key] = dict(rule=None)
                groups[key]['name'] = name
                members = {p:g for p,g in members.items() if g != key}
            for pid in ids:
                if key:
                    members[pid] = key
                else:
                    members.pop(pid, None)
            org['members'] = members
        elif action in ('delete','policy'):
            if not key:
                raise ValueError('请选择项目组')
            if action == 'delete':
                if key in members.values():
                    raise ValueError('请先移出组内项目')
                del groups[key]
            else:
                if body['rule'] is not None:
                    validate_rule(body['rule'])
                groups[key]['rule'] = body['rule']
        elif action == 'tags':
            key, tags = body['project'], body['tags']
            if not isinstance(key,str) or key not in index['names'] or not isinstance(tags,list) or len(tags)>16:
                raise ValueError('每个登记项目最多 16 个标签')
            if tags:
                org['tags'][key] = sorted({clean_text(t,24) for t in tags})
            else:
                org['tags'].pop(key, None)
        elif action == 'ignore':
            if not isinstance(body['key'],str) or not re.fullmatch('[0-9a-f]{64}',body['key']):
                raise ValueError('建议标识无效')
            org['ignored'] = list(dict.fromkeys([*org['ignored'], body['key']]))[-500:]
        elif action == 'restore':
            org['ignored'] = []
        elif action == 'signals':
            signals = body['signals']
            if not isinstance(signals,list) or any(k not in SIGNALS for k in signals):
                raise ValueError('识别条件无效')
            org['signals'] = [k for k in SIGNALS if k in signals]
        org['version'] = uuid.uuid4().hex
        db.execute('INSERT OR REPLACE INTO registry_meta(name,value) VALUES(?,?)',
                   (KEY, json.dumps(org, ensure_ascii=False)))
        return key
