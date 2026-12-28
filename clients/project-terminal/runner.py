"""Linux x86-64 launcher for one project. No user-supplied program or shell."""
import ctypes as c
import os
from pathlib import Path
import platform
import subprocess
import sys
import re


def local_proxy():
    # Optional workstation setting, never a project or WebSocket parameter.
    proxy = os.environ.get('XDOCKER_TERMINAL_HTTPS_PROXY', '')
    if not proxy:
        return {}
    match = re.fullmatch(r'http://(?:127[.]0[.]0[.]1|localhost|\[::1\]):([1-9][0-9]{0,4})/?', proxy)
    if not match or int(match[1]) > 65535:
        raise ValueError('Invalid workstation proxy')
    return {'HTTPS_PROXY': proxy, 'https_proxy': proxy, 'NO_PROXY': '127.0.0.1,localhost,::1'}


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
        # On Ubuntu /etc/resolv.conf points outside /etc. Grant only that file.
        resolver = Path('/etc/resolv.conf').resolve()
        extra = [(resolver, 4)] if resolver in (
            Path('/run/systemd/resolve/stub-resolv.conf'),
            Path('/run/systemd/resolve/resolv.conf')) else []
        for path, access in extra + [(project, writable), (home, writable), (tools, read),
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


EXECUTABLES = {'codex': 'vendor/x86_64-unknown-linux-musl/bin/codex',
               'claude': 'bin/claude', 'gemini': 'bin/gemini', 'opencode': 'bin/opencode'}


if __name__ == '__main__':
    tools, home = Path(sys.argv[1]), Path(sys.argv[2])
    mode, executor = sys.argv[3:5]
    project = Path.cwd()
    binary = tools / EXECUTABLES[executor]
    if executor != 'codex' and mode != 'open':
        raise ValueError
    args = {'open': [], 'login': ['login', '--device-auth'], 'status': ['login', 'status'],
            'start': ['-s', 'workspace-write', '-a', 'on-request', '--cd', str(project)]}[mode]
    if mode == 'start' and len(sys.argv) == 6:
        prompt = home / 'prompt.txt'
        args += ['--', prompt.read_text()]
        prompt.unlink()
    # Do not expose admin service environment, shell startup files or SSH agent.
    env = dict(HOME=str(home), CODEX_HOME=str(home / '.codex'), TMPDIR=str(home / 'tmp'),
               LANG='C.UTF-8', TERM='xterm-256color', COLORTERM='truecolor',
               PATH=str(binary.parent.parent / 'codex-path') + ':/usr/bin:/bin')
    if executor != 'codex':
        env.pop('CODEX_HOME')
        env['PATH'] = str(binary.parent) + ':/usr/bin:/bin'
    env.update(local_proxy())
    confine(project, home, tools)
    if mode == 'login':
        result = subprocess.run([str(binary), *args], env=env)
        if result.returncode:
            # Keep the CLI diagnostic visible in tmux until the user acknowledges it.
            try:
                input('登录未完成。请查看上方提示，按回车键返回重试。')
            except (EOFError, KeyboardInterrupt):
                pass
        sys.exit(result.returncode)
    os.execve(binary, [str(binary), *args], env)
