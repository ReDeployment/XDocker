"""Review-only project identities. Reuse the console registry without changing it."""
from contextlib import closing
import hmac
import os
from pathlib import Path
import secrets
import sqlite3
import uuid

from artifact_registry import KEY, SHA, decode, digest, encode, read_file, valid
from build_config import private, project_name
from resource_leases import check
from temporary_scan import directory

EXECUTORS = {'codex': 'Codex', 'claude': 'Claude', 'agy': 'AGY', 'maintainer': '项目维护者'}
GRANTS = 'review-grants'


def catalog(state):
    """Only canonical, enabled projects can own an inbox. Group names are display hints."""
    from project_groups import read_groups
    from project_identity import directory_index
    from registry_store import RegistryStore
    path = state.parent/'registry.sqlite3'
    check(not path.is_symlink() and path.is_file(), '项目登记暂不可用')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        index = directory_index(RegistryStore, db)
        org = read_groups(db, index)
        index['org'] = org
        projects = {}
        for r in db.execute('SELECT id,revision,name,directory FROM projects WHERE enabled=1 ORDER BY name,id'):
            project = r['id']
            if project not in index['names']:
                continue
            group = org['members'].get(project, '_none')
            leaf = Path(r['directory'] or '').name
            role = '插件源码' if leaf.startswith(('com.powerx.plugin.', 'com.powerx.plugins.')) else ''
            projects[project] = dict(id=project, name=r['name'], group=group, directory=r['directory'], role=role,
                                     workspace=org['groups'].get(group, {}).get('name', '未分组'),
                                     stamp=digest(encode(list(r)).encode()), executors=[])
    return projects, index


def key_dir(state):
    private(state)
    folder = state/GRANTS
    private(folder)
    return folder


def active(state, projects):
    """Return verification records internally. Never expose keys or hashes in API responses."""
    try:
        folder = key_dir(state)
    except FileNotFoundError:
        return {}
    clients = {}
    with os.scandir(folder) as entries:
        for item in entries:
            if not valid(item.name, KEY+r'\.json'):
                continue
            key = decode(read_file(folder/item.name, limit=4096))
            info = projects.get(key['project'])
            if not info or info['stamp'] != key['stamp']:
                continue
            check(valid(key['hash'], SHA) and key['executor'] in EXECUTORS, '项目复核凭据登记异常')
            clients[item.name[:-5]] = key
            if key['executor'] not in info['executors']:
                info['executors'].append(key['executor'])
    return clients


def exclusive(path, data):
    with directory(path.parent) as parent:
        fd = os.open(path.name, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
        with os.fdopen(fd, 'w') as stream:
            stream.write(encode(data)+'\n')
            stream.flush()
            os.fsync(fd)
        os.fsync(parent)


def grant(state, base, project, executor, client):
    """Trusted operator only. Neither a build credential nor an artifact key is a review key."""
    project_name(project)
    private(client.parent)
    private(state)
    check(executor in EXECUTORS and client.name not in ('', '.', '..')
          and not client.is_relative_to(state) and not client.is_relative_to(base),
          '请将复核凭据放在构建目录和工作站状态目录之外的私有目录')
    projects, _ = catalog(state)
    check(project in projects, '须指定已启用的主项目标识')
    (state/GRANTS).mkdir(mode=0o700, exist_ok=True)
    folder = key_dir(state)
    cid, token = uuid.uuid4().hex, secrets.token_hex(32)
    exclusive(client, dict(id=cid, token=token))
    exclusive(folder/(cid+'.json'), dict(project=project, executor=executor, stamp=projects[project]['stamp'],
                                         hash=digest(token.encode())))
    return dict(version=1, client_id=cid, project=project, executor=executor)


def revoke(state, cid):
    check(valid(cid, KEY), '凭据编号无效')
    with directory(key_dir(state)) as root:
        # Move the verifier out of the active set, never touch the client file.
        os.rename(cid+'.json', cid+'.revoked', src_dir_fd=root, dst_dir_fd=root)
        os.fsync(root)
    return dict(version=1, client_id=cid, revoked=True)


def authenticate(state, client, projects):
    private(client.parent)
    key = decode(read_file(client, limit=4096))
    check(valid(key.get('id'), KEY) and valid(key.get('token'), SHA), '复核凭据格式无效')
    grant = active(state, projects).get(key['id'])
    check(grant and hmac.compare_digest(grant['hash'], digest(key['token'].encode())),
          '复核凭据不匹配、已撤销或项目登记已变化')
    return dict(id=key['id'], project=grant['project'], executor=grant['executor'], stamp=grant['stamp'])
