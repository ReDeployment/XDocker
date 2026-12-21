"""Read-only adapter for archived PowerX Home dev transactions predating artifact handoff."""
import fcntl
import os
from pathlib import Path
import stat

from artifact_registry import (KEY, SHA, absent, check_source, decode, deliver, digest, encode, mark_removed,
                               owned, read_file, set_references, valid)
from resource_leases import check
from temporary_scan import directory

ARCHIVE = Path('/data/backups/migrations/PowerX')
ROOT = Path('/data/runtime/powerx-home')
TX = r'[0-9]{8}-[0-9]{6}-dev-[0-9a-f]{32}'


def snapshot(component):
    check(absent(ROOT/'pending.json'), 'Core 有待处理的切换')
    state = decode(read_file(ROOT/'versions.json'))[component]
    pins = ROOT/'protected.json'
    protected = [] if absent(pins) else decode(read_file(pins)).get(component, [])
    check(isinstance(state, dict) and isinstance(state.get('current'), dict)
          and (state.get('previous') is None or isinstance(state['previous'], dict)), 'Core 版本状态不完整')
    current = state['current']['name']
    previous = state['previous']['name'] if state.get('previous') else None
    check(valid(current) and (state.get('previous') is None or valid(previous)), 'Core 版本标识无效')
    with directory(ROOT/'dev'/component) as fd:
        check(os.readlink('current', dir_fd=fd) == 'releases/'+current, 'Core 运行链接与版本记录不一致')
    internal = state.get('protected', [])
    check(isinstance(internal, list) and isinstance(protected, list)
          and all(valid(v) for v in internal+protected), 'Core 保护清单异常')
    return dict(current=current, previous=previous, protected=sorted(set(internal+protected)))


def transaction(name, component):
    check(valid(name, TX), '切换归档标识无效')
    raw = read_file(ARCHIVE/name/'switch.json')
    tx = decode(raw)
    check(tx['archive'] == name and tx['component'] == component and tx['result'] == 'committed',
          '归档组件或完成状态不符')
    return tx, digest(raw)


def reconcile_core(db, client, base, data, now):
    component = client['component']
    check(client['project'] == 'PowerX' and client['instance'] == 'dev' and component in ('backend', 'web-admin')
          and Path(client['root']) == ROOT/'dev'/component/'releases', '仅适用于 Core 开发实例')
    with directory(ROOT) as parent:
        lock = os.open('.switch.lock', os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(lock, 'rb'):
            st = os.fstat(lock)
            check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid(), '切换锁异常')
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            refs = snapshot(component)
            if data['action'] == 'core-references':
                set_references(db, client, refs, now)
                return None
            row = check_source(db, client, base, data)
            up, first = transaction(data['update'], component)
            end, last = transaction(data['cleanup'], component)
            version = up['candidate']
            check(not row['client'] and up['action'] == 'update' and up['job_id'] == row['owner']
                  and up['source_directory'] == row['path'] and end['action'] == 'restore'
                  and isinstance(end['updates'], list) and up['archive'] in end['updates']
                  and end['cleanup'] == 'removed' and end['cleanup_target'] == version == end['retire'],
                  '移交与回收归档未形成同一条记录')
            check(row['tool'].startswith('job.') and valid(row['owner'], KEY) and valid(row['revision'], SHA)
                  and version['name'] == 'dev-'+row['revision'][:12]+'-'+row['tool'][4:]
                  and Path(row['path']).name == 'artifacts-'+row['tool'][4:] and version['provenance'] == 'matched'
                  and version['source_sha256'] == version['upload_sha256'] == row['revision']
                  and version['job_id'] == row['owner'] and version['tool_id'] == row['tool']
                  and all(valid(version[k], SHA) for k in ('receipt_sha256','digest','id'))
                  and (not row['receipt'] or row['receipt'] == version['receipt_sha256']), '历史制品身份不符')
            check(row['created'] <= up['started'] <= up['recorded'] <= end['started'] <= end['recorded'] <= now+1
                  and row['released'] <= end['recorded'], '归档时间顺序异常')
            name = version['name']
            check(name not in (refs['current'], refs['previous'], *refs['protected']), 'Core 仍保留此版本')
            evidence = dict(update=up['archive'], cleanup=end['archive'], update_sha256=first, cleanup_sha256=last)
            deliver(db, client, row, name, int(up['recorded']), digest(encode(evidence).encode()))
            mark_removed(db, client, owned(db, client, row['id']), int(end['recorded']), historical=True)
            return evidence
