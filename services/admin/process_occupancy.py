"""Same-account occupancy for inventory, per-file tracking and last-moment guards."""
from collections import defaultdict
import json
import os
import re
import socket
import stat
import time

import process_probe as probe

SOCKET = '/run/xdocker-occupancy.sock'
WARNING = '同账号进程占用未全部核实，暂停隔离和移除'
MAX_DETAILS = 96
PROGRAM = re.compile(r'(?:systemd|sshd|gpg-agent|git(?:-remote-http)?|python(?:[23](?:\.\d+)?)?|'
                     r'nginx|node|go|bash|sh|zsh|make|java|pnpm|npm|codex|claude|postgres|redis-server)')


def supplement(pairs):
    """No user- or configuration-selected endpoint. Authenticate both ends locally."""
    info = os.lstat(SOCKET)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid or stat.S_IMODE(info.st_mode) != 0o660:
        raise PermissionError
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        stream.settimeout(7)
        stream.connect(SOCKET)
        if probe.peer(stream) != 0:
            raise PermissionError
        stream.sendall(probe.MAGIC + b''.join(probe.PAIR.pack(*pair) for pair in pairs))
        stream.shutdown(socket.SHUT_WR)
        packet = probe.receive(stream, probe.MAX_REPLY)
    return decode(packet, pairs)


def decode(packet, pairs):
    if not packet.startswith(probe.MAGIC):
        raise ValueError('version')
    salt, rows = json.loads(packet[len(probe.MAGIC):])
    if not re.fullmatch('[0-9a-f]{32}', salt) or not isinstance(rows, list) or len(rows) != len(pairs):
        raise ValueError('reply')
    for expected, (pid, tick, state, tags) in zip(pairs, rows):
        if (type(pid) is not int or type(tick) is not int or (pid, tick) != expected or
                state not in ('ok', 'denied', 'changed', 'gone', 'limit', 'error') or
                not isinstance(tags, dict) or any(not re.fullmatch('[0-9a-f]{64}', key)
                or type(mask) is not int or mask not in range(1, 8) for key, mask in tags.items())):
            raise ValueError('identity or reference')
    return bytes.fromhex(salt), rows


def label(proc):
    """Expose closed categories, never arbitrary program names or cgroup paths."""
    try:
        name = (proc/'comm').read_text(errors='replace').strip()
        if name.startswith('codex-'):
            name = 'codex'
        if PROGRAM.fullmatch(name):
            return name
    except OSError:
        pass
    return ''


class References(defaultdict):
    def __init__(self, scopes=None):
        self.scopes = scopes or probe.SCOPES
        super().__init__(set)
        self.tags = {}
        self.labels = {}
        self.summary = dict(at=int(time.time()), direct=0, assisted=0, unknown=0, gone=0,
                            helper='unused', details=[], verified=[])

    def remember(self, nonce, tags, pid):
        if tags:
            index = self.tags.setdefault(nonce, defaultdict(dict))
            for key, mask in tags.items():
                index[key][pid] = mask

    def matches(self, path):
        matches = {}
        for nonce, index in self.tags.items():
            for pid, mask in index.get(probe.token(nonce, path), {}).items():
                matches[pid] = matches.get(pid, 0) | mask
        return matches

    def detail(self, pid, mask, reason):
        self.summary['unknown'] += 1
        if len(self.summary['details']) < MAX_DETAILS:
            self.summary['details'].append(dict(pid=pid, program=self.labels.get(pid,''), fields=mask,
                                                reason=reason))

    def complete(self, blocked):
        if not blocked:
            return
        for pid, _, mask in blocked[probe.LIMIT:]:
            self.detail(pid, mask, 'limit')
        blocked = blocked[:probe.LIMIT]
        requested = [(pid, tick) for pid, tick, _ in blocked]
        try:
            # An installed privileged helper only covers its pinned host paths.
            if any(not p.startswith(probe.SCOPES) for p in self.scopes):
                raise PermissionError
            salt, rows = supplement(requested)
        except FileNotFoundError:
            self.summary['helper'] = 'absent'
        except PermissionError:
            self.summary['helper'] = 'permission'
        except (OSError, ValueError, TypeError, RecursionError):
            self.summary['helper'] = 'failed'
        else:
            self.summary['helper'] = 'ready'
            for (_, _, mask), (pid, _, state, tags) in zip(blocked, rows):
                self.remember(salt, tags, pid)
                if state in ('ok', 'gone'):
                    self.summary['assisted' if state == 'ok' else 'gone'] += 1
                    if state == 'ok' and len(self.summary['verified']) < MAX_DETAILS:
                        self.summary['verified'].append(dict(pid=pid, fields=mask, program=self.labels.get(pid,'')))
                else:
                    self.detail(pid, mask, state)
            return
        for pid, _, mask in blocked:
            self.detail(pid, mask, 'denied')

    def scan(self, warnings):
        blocked = []
        nonce = os.urandom(16)
        uid = os.getuid()
        for proc in probe.ROOT.iterdir():
            if not proc.name.isdecimal() or int(proc.name) == os.getpid():
                continue
            pid = int(proc.name)
            tags = {}
            try:
                if proc.stat().st_uid != uid:
                    continue
                tick, state = probe.identity(proc)
                if state in (b'Z', b'X'):
                    # The group leader can exit while another thread still holds files.
                    if any(t.name != proc.name for t in (proc/'task').iterdir()):
                        self.detail(pid, 0, 'changed')
                    else:
                        self.summary['gone'] += 1
                    continue
                self.labels[pid] = label(proc)
                denied = (probe.inspect(proc, nonce, tags) if self.scopes == probe.SCOPES
                          else probe.inspect(proc, nonce, tags, self.scopes))
                if probe.identity(proc)[0] != tick or proc.stat().st_uid != uid:
                    self.detail(pid, 0, 'changed')
                elif denied:
                    blocked.append((pid, tick, denied))
                else:
                    self.summary['direct'] += 1
            except (FileNotFoundError, ProcessLookupError):
                try:
                    probe.identity(proc)
                except (FileNotFoundError, ProcessLookupError):
                    self.summary['gone'] += 1
                except (OSError, ValueError, IndexError):
                    self.detail(pid, 0, 'error')
                else:
                    self.detail(pid, 0, 'changed')
            except OverflowError:
                self.detail(pid, 0, 'limit')
            except (OSError, ValueError, IndexError):
                self.detail(pid, 0, 'error')
            finally:
                # A missing field does not invalidate a positive observation.
                self.remember(nonce, tags, pid)
        self.complete(blocked)
        if self.summary['unknown']:
            warnings.add(WARNING)


def matched(refs, path):
    return refs.matches(path) if isinstance(refs, References) else {}


def covered(refs, path):
    # Never treat an out-of-scope lookup as evidence that a live target is idle.
    return not isinstance(refs, References) or (str(path).startswith(refs.scopes) and '..' not in path.parts)


def mark_directory(refs, path, row):
    hits = matched(refs, path)
    if hits:
        row['risks'].add('进程引用')
        row['risks'].update('进程 PID '+str(pid) for pid in hits)
        row['processCount'] = len(hits)
        row['processes'] = [dict(pid=pid, program=refs.labels.get(pid,''), fields=hits[pid])
                            for pid in sorted(hits)[:20]]
