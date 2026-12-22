"""One bounded request for metadata of private development outputs. Installed as a fixed copy."""
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import sys

ROOT = Path('/data')
PREFIX = b'XDD1'
MAX_REQUEST = 128 * 1024
MAX_REPLY = 64 * 1024
LIMIT = 128
MAX_ENTRIES = 65536
MAX_DEPTH = 16
FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
OUTPUTS = frozenset(('artifacts', 'output', 'reports', 'test-reports', 'test-results', 'verification',
                     'playwright-report', 'screenshots', 'videos', 'traces', 'evidence', 'preview-artifacts'))
JOB = re.compile(r'(?:job\.|artifacts-)[A-Za-z0-9_.-]+')
VALIDATION = re.compile(r'(?:[A-Za-z0-9_]+-)*(?:validation|verification|acceptance|smoke|test)-[0-9]{8}(?:-[A-Za-z0-9_-]+)?')
EXCLUDED = re.compile(r'(?i)(?:^|[._-])(?:auth|password|passwd|private|secret[s]?|token[s]?|cookie[s]?|credential[s]?|'
                      r'config[s]?|conf|oauth|cert[s]?|certificates|keys?|kms|ssl|env|vault|ssh|gnupg|docker|kube|git|'
                      r'backup[s]?|rollback|restore|archive[s]?|current|previous|uploads?|storage|db|databases?|postgres(?:ql)?|'
                      r'pgdata|mysql|mongo(?:db)?|redis|logs?|volumes?|attachments?|tenants?|users?|customers?|accounts?|'
                      r'orders?|payments?|billing|userdata|data|media|sqlite[3]?|dump|pem|p12|pfx|sql|bak|ini|toml|ya?ml|'
                      r'pg_wal|pg_tblspc|pg_version|keystore|keyring|netrc|id_rsa|id_ed25519)(?:[._-]|$)')
METRICS = ('files', 'directories', 'bytes', 'newest', 'protected')
STATES = frozenset(('ok', 'changed', 'unavailable', 'limit'))


def permitted(parts, uid):
    """Positive output locations only. No backup, project root, arbitrary file, or home lookup."""
    if (not 3 <= len(parts) <= 24 or any(not re.fullmatch(r'[a-zA-Z0-9_@.+-]{1,255}', part)
            or part in ('.', '..') or EXCLUDED.search(part) for part in parts)):
        return False
    area, project, *rest = parts
    if area == 'runtime' and project.startswith('home-build-'):
        return project == 'home-build-'+str(uid) and bool(JOB.fullmatch(rest[0])) and rest[-1] in OUTPUTS
    if area == 'runtime' and len(rest) == 1 and VALIDATION.fullmatch(rest[0]):
        return not project.startswith('.')
    if rest[-1] not in OUTPUTS:
        return False
    if area == 'runtime':
        return not project.startswith('.') and (len(rest)==1 or any(n in OUTPUTS for n in rest[:-1])
                or rest[0] in ('home','dev','test','qa','stage','staging','development','sandbox'))
    if area == 'workspace':
        return (project.startswith('.') and '-' in project and not project.startswith('..')
                or '.runtime' in rest[:-1] or any(JOB.fullmatch(n) for n in rest[:-1]))
    return area == 'worktrees' and len(rest) >= 2


def identity(info):
    return [info.st_dev, info.st_ino, info.st_uid, info.st_mtime_ns, info.st_ctime_ns]


def private_root(info):
    return stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700


def mount(fd):
    for line in Path('/proc/self/fdinfo/'+str(fd)).read_bytes().splitlines():
        if line.startswith(b'mnt_id:'):
            return int(line.split()[1])
    raise ValueError


def pin(parts, uid, expected):
    if not permitted(parts, uid):
        raise ValueError
    fd = os.open(ROOT, FLAGS | os.O_PATH)
    try:
        base = mount(fd)
        for part in parts:
            parent = os.fstat(fd)
            # The caller must be able to reach and list the parent independently.
            bits = 0o500 if parent.st_uid == uid else 0o005
            if parent.st_mode & bits != bits:
                raise ValueError
            child = os.open(part, FLAGS | os.O_PATH, dir_fd=fd)
            os.close(fd)
            fd = child
            if mount(fd) != base:
                raise ValueError
        info = os.fstat(fd)
        if not private_root(info) or identity(info) != expected:
            raise FileNotFoundError
        return os.open('.', FLAGS | os.O_RDONLY, dir_fd=fd), base
    finally:
        os.close(fd)


def count(fd, base, uid, depth, totals, budget):
    """Use path descriptors only for regular files. Never read their content."""
    before = identity(os.fstat(fd))
    if depth > MAX_DEPTH:
        raise OverflowError
    with os.scandir(fd) as entries:
        for entry in entries:
            budget[0] -= 1
            if budget[0] < 0:
                raise OverflowError
            if (entry.name.startswith('.') or EXCLUDED.search(entry.name)
                    or entry.name.lower() in ('plugins','runtime','node_modules','source','src','home')):
                totals['protected'] += 1
                continue
            child = os.open(entry.name, os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=fd)
            try:
                info = os.fstat(child)
                # File bind mounts can have the same device ID. Check them as well as directories.
                if info.st_uid not in (0,uid) or mount(child) != base:
                    totals['protected'] += 1
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    totals['files'] += 1
                    totals['bytes'] += info.st_blocks*512
                    totals['newest'] = max(totals['newest'], info.st_mtime_ns)
                elif stat.S_ISDIR(info.st_mode):
                    reader = os.open('.', FLAGS | os.O_RDONLY, dir_fd=child)
                    try:
                        totals['directories'] += 1
                        count(reader, base, uid, depth+1, totals, budget)
                    finally:
                        os.close(reader)
                else:
                    totals['protected'] += 1
            finally:
                os.close(child)
    if identity(os.fstat(fd)) != before:
        raise FileNotFoundError


def measure(parts, uid, expected, budget):
    try:
        fd, base = pin(parts, uid, expected)
        try:
            values = dict.fromkeys(METRICS, 0)
            count(fd, base, uid, 0, values, budget)
            again, _ = pin(parts, uid, expected)
            os.close(again)
            return ['ok', values]
        finally:
            os.close(fd)
    except FileNotFoundError:
        return ['changed', {}]
    except OverflowError:
        return ['limit', {}]
    except (OSError, ValueError):
        return ['unavailable', {}]


def receive(conn, limit):
    data = bytearray()
    while len(data) <= limit:
        part = conn.recv(min(65536, limit+1-len(data)))
        if not part:
            if data.startswith(PREFIX):
                return json.loads(data[len(PREFIX):])
            break
        data.extend(part)
    raise ValueError


def peer(conn):
    return struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def serve(conn, uid):
    if uid <= 0 or peer(conn) != uid:
        raise PermissionError
    conn.settimeout(3)
    packet = receive(conn, MAX_REQUEST)
    if not isinstance(packet, list) or not 1 <= len(packet) <= LIMIT:
        raise ValueError
    for path, expected in packet:
        if (not isinstance(path, str) or len(path) > 2048 or not permitted(path.split('/'), uid)
                or not isinstance(expected, list) or len(expected)!=5
                or not all(type(v) is int and 0 <= v < 2**64 for v in expected)):
            raise ValueError
    budget = [MAX_ENTRIES]
    # Replies correspond to request order. No paths, file names, raw bytes or errors are returned.
    rows = [measure(p.split('/'), uid, ident, budget) for p, ident in packet]
    reply = PREFIX + json.dumps(rows, separators=(',', ':')).encode()
    if len(reply) > MAX_REPLY:
        raise ValueError
    conn.sendall(reply)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2 or os.getuid() != 0:
            raise ValueError
        with socket.socket(fileno=0) as stream:
            serve(stream, int(sys.argv[1]))
    except (OSError, ValueError, IndexError, TypeError, RecursionError, struct.error):
        sys.exit(1)
