"""Fixed, stand-alone Linux probe for a single configured account.

The system copy is pinned outside the checkout. No plugin, configuration, path
or command from the caller is loaded. Only PID/start tick pairs are accepted.
"""
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import sys

MAGIC = b'XDP1'
PAIR = struct.Struct('!IQ')
LIMIT = 512
MAX_REPLY = 2 * 1024 * 1024
ROOT = Path('/proc')
CWD, EXE, OPEN = 1, 2, 4
SCOPES = ('/data/runtime/', '/data/workspace/', '/data/worktrees/', '/data/backups/migrations/')


def receive(stream, size):
    data = bytearray()
    while len(data) <= size:
        chunk = stream.recv(min(65536, size + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise ValueError('size')


def peer(stream):
    return struct.unpack('3i', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def identity(proc):
    # The comm field may contain spaces and parentheses. Field 22 is starttime.
    tail = (proc/'stat').read_bytes().rsplit(b') ', 1)[-1].split()
    return int(tail[19]), tail[0]


def same_user(proc, uid):
    if proc.stat().st_uid != uid:
        return False
    for row in (proc/'status').read_bytes().splitlines():
        if row.startswith(b'Uid:'):
            return row.split()[1:] == [str(uid).encode()] * 4
    return False


def token(nonce, path):
    return hashlib.sha256(nonce + os.fsencode(path)).hexdigest()


def mark(tags, nonce, target, kind, scopes=SCOPES):
    # Include ancestors so a file inside a candidate protects that whole tree.
    # Never expose the link target, its basename or any text from /proc.
    if not target.startswith(scopes):
        return
    for path in {target, target.removesuffix(' (deleted)')}:
        depth = 0
        while path and (path+'/').startswith(scopes):
            depth += 1
            if depth > 128 or len(tags) >= 16384:
                raise OverflowError
            key = token(nonce, path)
            tags[key] = tags.get(key, 0) | kind
            path = path.rpartition('/')[0]


def inspect(proc, nonce, tags, scopes=SCOPES):
    """Read links only. A descriptor that closed between list and read is normal."""
    failed = 0
    for field, kind in (('cwd', CWD), ('exe', EXE)):
        try:
            mark(tags, nonce, os.readlink(proc/field), kind, scopes)
        except PermissionError:
            failed |= kind
    try:
        with os.scandir(proc/'fd') as links:
            for n, link in enumerate(links):
                if n >= 32768:
                    raise OverflowError
                try:
                    mark(tags, nonce, os.readlink(link.path), OPEN, scopes)
                except FileNotFoundError:
                    continue
                except PermissionError:
                    failed |= OPEN
    except PermissionError:
        failed |= OPEN
    return failed


def check(pid, tick, uid, nonce):
    proc = ROOT / str(pid)
    try:
        if identity(proc)[0] != tick or not same_user(proc, uid):
            return 'changed', {}
        tags = {}
        failed = inspect(proc, nonce, tags)
        if identity(proc)[0] != tick or not same_user(proc, uid):
            return 'changed', {}
        return ('denied' if failed else 'ok'), tags
    except (FileNotFoundError, ProcessLookupError):
        try:
            identity(proc)
        except (FileNotFoundError, ProcessLookupError):
            return 'gone', {}
        return 'changed', {}
    except PermissionError:
        return 'denied', {}
    except OverflowError:
        return 'limit', {}
    except (OSError, IndexError, ValueError):
        return 'error', {}


def serve(stream, uid):
    if uid <= 0 or peer(stream) != uid:
        raise PermissionError
    stream.settimeout(3)
    packet = receive(stream, len(MAGIC) + LIMIT * PAIR.size)
    if not packet.startswith(MAGIC) or len(packet) <= len(MAGIC):
        raise ValueError('request')
    pairs = list(PAIR.iter_unpack(packet[len(MAGIC):]))
    if any(not pid or not tick for pid, tick in pairs) or len({pid for pid, _ in pairs}) != len(pairs):
        raise ValueError('identity')
    nonce = os.urandom(16)
    rows, count = [], 0
    for pid, tick in pairs:
        state, tags = check(pid, tick, uid, nonce)
        count += len(tags)
        if count > 24576:
            raise OverflowError
        rows.append([pid, tick, state, tags])
    reply = json.dumps([nonce.hex(), rows], separators=(',', ':')).encode()
    if len(reply) > MAX_REPLY:
        raise OverflowError
    stream.sendall(MAGIC + reply)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2 or os.getuid() != 0:
            raise PermissionError
        with socket.socket(fileno=0) as conn:
            serve(conn, int(sys.argv[1]))
    except (OSError, ValueError, IndexError, OverflowError, struct.error):
        # Do not include the request, process metadata or exception in logs.
        sys.exit(1)
