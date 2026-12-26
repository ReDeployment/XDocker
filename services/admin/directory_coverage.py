"""Separate protected boundaries, measured outputs and real inventory gaps.

No boundary result confers ownership, permits a write or adds a file to the cleanup list.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import socket
import stat

import directory_probe as probe
from temporary_scope import safe_directory

SOCKET = '/run/xdocker-directory-check.sock'
PROTECTED = '含受限目录，整体保留'
INHERITED = '上层含受限目录，随上层保留'
PARTIAL_PARENT = '上层核验未完成'
INCOMPLETE = '部分目录未能核实，暂停隔离和移除'
LIMIT = 384


from workstation_paths import layout


def category(path, info, data):
    """Only a known, service-private directory can be treated as an opaque boundary."""
    if (not layout(data).scope(path) or '..' in path.parts or not stat.S_ISDIR(info.st_mode)
            or info.st_uid == os.getuid() or info.st_mode & 0o077):
        return ''
    parts = layout(data).relative(path).parts
    if len(parts)<3 or parts[0] not in ('runtime','workspace','worktrees'):
        return ''
    if probe.private_root(info) and probe.permitted(parts, os.getuid()):
        return 'output'
    for name in reversed(parts):
        name = name.lower()
        if name in ('db','postgres','pgdata','postgresql','databases','database','mysql','redis','mongo'):
            return 'database'
        if name in ('upload','uploads','attachments','storage','customers','media'):
            return 'business'
        if name in ('config','private','keys','secrets','conf','certs','.env'):
            return 'private'
        if name in ('logs','log'):
            return 'logs'
    return 'service'


def boundary_stat(path):
    from temporary_scan import directory
    with directory(path.parent) as fd:
        return os.stat(path.name, dir_fd=fd, follow_symlinks=False)


def token(path, info):
    return hashlib.sha256(os.fsencode(path)+b'\0'+str(probe.identity(info)).encode()).hexdigest()


def supplement(request):
    info = os.lstat(SOCKET)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid or stat.S_IMODE(info.st_mode) != 0o660:
        raise PermissionError
    raw = probe.PREFIX + json.dumps(request, separators=(',',':')).encode()
    if len(raw)>probe.MAX_REQUEST:
        raise OverflowError
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        stream.settimeout(9)
        stream.connect(SOCKET)
        if probe.peer(stream) != 0:
            raise PermissionError
        stream.sendall(raw)
        stream.shutdown(socket.SHUT_WR)
        rows = probe.receive(stream, probe.MAX_REPLY)
    if not isinstance(rows,list) or len(rows)!=len(request):
        raise ValueError
    for result, stats in rows:
        fields = probe.METRICS if result=='ok' else ()
        if (result not in probe.STATES or not isinstance(stats,dict) or set(stats)!=set(fields)
                or any(type(n) is not int or not 0<=n<2**63 for n in stats.values())
                or sum(stats.get(k,0) for k in ('files','directories','protected'))>probe.MAX_ENTRIES):
            raise ValueError
    return rows


class Coverage:
    """Group by the nearest public inventory item. Never publish internal subdirectory names."""
    def __init__(self, data, warnings):
        self.data, self.warnings = data, warnings
        self.boundaries, self.issues = {}, {}
        self.unassociated = {}
        self.helper = 'unused'

    def scope_gap(self, path, exc):
        # A parent may be visited by discovery, loose-file indexing and the resource walk.
        # Count it once. No explicit path leaves the scanner if there is no known parent row.
        self.unassociated[path] = ('permission' if isinstance(exc, PermissionError) else
                                   'changed' if isinstance(exc, FileNotFoundError) else 'error')

    def boundary(self, path, row=None, info=None):
        try:
            info = info or boundary_stat(path)
        except OSError:
            return False
        group = category(path, info, self.data)
        if not group:
            return False
        if path not in self.boundaries and len(self.boundaries)>=LIMIT:
            self.warnings.add('受限目录数量超过核验上限')
            return False
        old = self.boundaries.get(path)
        if old and probe.identity(old[0])!=probe.identity(info):
            self.warnings.add('受限目录在盘点时发生变化')
            return False
        self.boundaries[path] = (info, group, row or (old and old[2]))
        if row:
            row['risks'].add(PROTECTED)
        return True

    def gap(self, row, reason):
        row['risks'].add('扫描不完整')
        self.issues.setdefault(row['id'], Counter())[reason] += 1

    def check(self):
        paths = [p for p, (_, group, _) in self.boundaries.items() if group=='output']
        if not paths:
            return {}
        request = [(str(layout(self.data).relative(p)),probe.identity(self.boundaries[p][0])) for p in paths]
        try:
            if len(request)>probe.LIMIT:
                raise OverflowError
            if any(probe.ROOT/rel != path for (rel,_),path in zip(request,paths)):
                raise PermissionError
            response = supplement(request)
            self.helper = 'ready'
            return dict(zip(paths, response))
        except FileNotFoundError:
            self.helper = 'absent'
        except PermissionError:
            self.helper = 'permission'
        except OverflowError:
            self.helper = 'limit'
        except (ValueError, TypeError, RecursionError, OSError):
            self.helper = 'failed'
        return {p:('unavailable',{}) for p in paths}

    def finish(self, rows, previous=None):
        measured = self.check()
        by_path = {Path(row['path']):row for row in rows}
        by_id = {row['id']:row for row in rows}
        entries, stamps, settled = {}, {}, []
        last = {v.get('path'):v for v in (previous or {}).get('items',[])}

        def group(path, row):
            display = row['path'] if row else str(path)
            return entries.setdefault(display,dict(path=display, item=row['id'] if row else '',
                measured=0, protected=0, files=0, bytes=0, directories=0, skipped=0,
                reasons=Counter(), categories=Counter()))

        for path, (info, kind, row) in self.boundaries.items():
            row = row or next((by_path[q] for q in (path,*path.parents) if q in by_path), None)
            # Outside an inventory item, only an already public development output can be named.
            if not row and (kind!='output' or not all(safe_directory(n) or n=='.runtime'
                    for n in layout(self.data).relative(path).parts)):
                self.warnings.add('有受限目录无法关联到盘点项')
                self.unassociated[path] = 'unassigned'
                continue
            entry = group(path,row)
            if row:
                row['risks'].add(PROTECTED)
            state, values = measured.get(path, ('protected', {}))
            try:
                if probe.identity(boundary_stat(path))!=probe.identity(info):
                    state = 'changed'
            except OSError:
                state = 'changed'
            if state in ('protected','ok'):
                settled.append(token(path,info))
                if state=='protected':
                    entry['protected'] += 1
                    entry['categories'][kind] += 1
                else:
                    entry['measured'] += 1
                    entry['skipped'] += values['protected']
                    for key in ('files','directories','bytes'):
                        entry[key] += values[key]
                    stamps.setdefault(entry['path'], []).append([token(path,info),values['newest']])
                    while row:
                        row['size'] += values['bytes']
                        row['modified'] = max(row['modified'],values['newest']//10**9)
                        row = by_id.get(row['parent'])
            else:
                self.warnings.add(INCOMPLETE)
                entry['reasons'][state] += 1
                if row:
                    row['risks'].add('扫描不完整')
        for key, reasons in self.issues.items():
            row = by_id[key]
            group(Path(row['path']),row)['reasons'].update(reasons)
        if self.unassociated:
            group('未关联到资源的盘点位置', None)['reasons'].update(self.unassociated.values())
            self.warnings.add(INCOMPLETE)
        for entry in entries.values():
            before = last.get(entry['path'])
            entry['unknown'] = sum(entry['reasons'].values())
            if entry['measured']:
                stamp = [sorted(stamps[entry['path']]),entry['files'],entry['directories'],entry['bytes'],entry['skipped']]
                entry['signature'] = hashlib.sha256(json.dumps(stamp).encode()).hexdigest()
                if before and before.get('signature') and not entry['unknown'] and not before.get('unknown'):
                    entry['changed'] = before['signature']!=entry['signature']
            if entry['item']:
                by_id[entry['item']]['directoryCheck'] = {k:entry[k] for k in ('protected','measured','unknown','bytes')}
        # Include a failed or restricted descendant in ancestor protection, even if discovered late.
        for row in reversed(rows):
            if row['parent']:
                by_id[row['parent']]['risks'].update(row['risks'] & {PROTECTED,'扫描不完整'})
        items = sorted(entries.values(), key=lambda v:(-v['unknown'],-v['bytes'],v['path']))
        return dict(helper=self.helper, items=items, settled=settled,
                    **{k:sum(v[k] for v in items) for k in ('measured','protected','unknown','files','bytes','skipped')})
