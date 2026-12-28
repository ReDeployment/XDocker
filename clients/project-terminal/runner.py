"""Linux x86-64 launcher for one project. No user-supplied program or shell."""
import ctypes as c
import os
from pathlib import Path
import platform
import sys


def confine(project, home, tools):
    # Linux Landlock ABI >= 3. Always enforce TRUNCATE and cross-directory REFER.
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        raise RuntimeError('Linux x86-64 required')
    libc = c.CDLL(None, use_errno=True)

    def checked(ret):
        if ret < 0:
            raise OSError(c.get_errno(), os.strerror(c.get_errno()))
        return ret

    class Beneath(c.Structure):
        _pack_ = 1
        _fields_ = [('access', c.c_uint64), ('parent', c.c_int32)]

    if checked(libc.syscall(444, 0, 0, 1)) < 3:
        raise RuntimeError('Landlock ABI 3 required')
    all_fs = (1 << 15) - 1
    writable = all_fs & ~((1 << 6) | (1 << 11))  # no device creation
    read = 1 | 4 | 8
    rules = c.c_uint64(all_fs)
    handle = checked(libc.syscall(444, c.byref(rules), c.sizeof(rules), 0))
    try:
        for path, access in [(project, writable), (home, writable), (tools, read),
                             ('/usr', read), ('/etc', 4 | 8), ('/proc/self', 4 | 8),
                             ('/dev/null', 6), ('/dev/tty', 6), ('/dev/urandom', 4),
                             ('/dev/pts', 4 | 8)]:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                checked(libc.syscall(445, handle, 1, c.byref(Beneath(access, fd)), 0))
            finally:
                os.close(fd)
        checked(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
        checked(libc.syscall(446, handle, 0))
    finally:
        os.close(handle)


if __name__ == '__main__':
    tools, home = Path(sys.argv[1]), Path(sys.argv[2])
    mode = sys.argv[3]
    project = Path.cwd()
    binary = tools / 'vendor/x86_64-unknown-linux-musl/bin/codex'
    args = {'login': ['login', '--device-auth'], 'status': ['login', 'status'],
            'start': ['-s', 'workspace-write', '-a', 'on-request', '--cd', str(project)]}[mode]
    if mode == 'start' and len(sys.argv) == 5:
        prompt = home / 'prompt.txt'
        args += ['--', prompt.read_text()]
        prompt.unlink()
    # Do not expose admin service environment, shell startup files or SSH agent.
    env = dict(HOME=str(home), CODEX_HOME=str(home / '.codex'), TMPDIR=str(home / 'tmp'),
               LANG='C.UTF-8', TERM='xterm-256color', COLORTERM='truecolor',
               PATH=str(binary.parent.parent / 'codex-path') + ':/usr/bin:/bin')
    confine(project, home, tools)
    os.execve(binary, [str(binary), *args], env)
