"""Project reporting links. Never alter job labels, admission or protected paths."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re

from native_services import host_directory
from registry_store import RegistryError
from project_groups import read_groups

KEY = 'workstation:aliases'


def directory_index(store, db, *, resolve_paths=False):
    owners = dict(db.execute('SELECT entry,project FROM project_entries')) if store._has_project_entries(db) else {}
    rows = [dict(row) for row in db.execute('SELECT id,name,directory FROM projects ORDER BY id')]
    ids = {r['id']: owners.get(r['id'], r['id']) for r in rows}
    names = {r['id']: r['name'] for r in rows if r['id'] not in owners}
    directories = defaultdict(set)
    candidates = defaultdict(set)
    for row in rows:
        directory = row['directory']
        if not directory:
            continue
        owner = ids[row['id']]
        directories[directory].add(owner)
        path = host_directory(directory) if resolve_paths else None
        if path:
            directories[str(path)].add(owner)
        # Never collapse generic names such as "source", "PowerX" or "app".
        label = Path(directory).name
        if re.fullmatch(r'com\.powerx\.plugins?\.[\w.-]+', label) and label not in ids:
            candidates[label].add(owner)
    aliases = {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1}
    ambiguous = {k: sorted(v) for k, v in candidates.items() if len(v) > 1}
    saved = db.execute('SELECT value FROM registry_meta WHERE name=?', (KEY,)).fetchone()
    manual = {key: ids[owner] for key, owner in (json.loads(saved[0]) if saved else {}).items()
              if owner in ids and key not in ids}
    revision = hashlib.sha256(json.dumps([rows, ids, manual], sort_keys=True).encode()).hexdigest()
    return dict(names=names, links={**aliases, **ids, **manual}, manual=manual,
                ambiguous=ambiguous, revision=revision,
                directories={k: sorted(v) for k, v in directories.items()})


def identities(app, *, detail=False, resolve_paths=False):
    hub = app.extensions.get('service_hub')
    if not hub:
        return dict(names={}, links={}, directories={})
    try:
        with hub.store.connection() as db:
            index = directory_index(hub.store, db, resolve_paths=resolve_paths)
            index['org'] = read_groups(db, index)
    except (RegistryError, OSError, json.JSONDecodeError):
        if detail:
            raise
        # A registry failure must not prevent reading raw workstation records.
        return dict(names={}, links={}, directories={}, unavailable=True)
    if detail:
        return index
    return {k: index[k] for k in ('names', 'links', 'directories', 'org')}


def save_aliases(store, identifier, body):
    if not isinstance(body, dict) or body.keys() != {'aliases', 'revision'}:
        raise ValueError('请检查关联参数')
    labels = body['aliases']
    if (not isinstance(labels, list) or len(labels) > 64 or
            any(not isinstance(k, str) or not re.fullmatch(r'[\w.+@-]{1,80}', k) for k in labels)):
        raise ValueError('每个别名最多 80 个字符，支持文字、数字及 . + @ _ -')
    with store.connection(write=True) as db:
        index = directory_index(store, db)
        if identifier not in index['names'] or index['revision'] != body['revision']:
            raise ValueError('项目登记或关联已变化，请刷新后再试')
        updated = {k: v for k, v in index['manual'].items() if v != identifier}
        for label in labels:
            if (label in index['links'] and label not in index['manual']) or label in updated:
                raise ValueError('该标识已有关联，请先核对项目归属')
            updated[label] = identifier
        db.execute('INSERT OR REPLACE INTO registry_meta(name,value) VALUES(?,?)',
                   (KEY, json.dumps(updated, sort_keys=True)))
    return sorted(set(labels))
