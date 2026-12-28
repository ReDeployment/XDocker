"""Linux x86-64 launcher for one project. No user-supplied program or shell."""
import ctypes as c
import os
from pathlib import Path
import platform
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


def confine(project, home, tools, codex_home=None):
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
        if codex_home is not None:
            # Only the native CLI or its dedicated package, never the whole home directory.
            extra.extend([(tools, read if tools.is_dir() else 1 | 4), (codex_home, writable)])
        else:
            extra.append((tools, read))
        for path, access in extra + [(project, writable), (home, writable),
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


EXECUTABLES = {'codex': 'codex', 'shell': 'bash', 'claude': 'bin/claude', 'gemini': 'bin/gemini', 'opencode': 'bin/opencode'}


def codex_bundle(binary):
    root = binary.parent.parent
    if (root.parent == Path.home() / '.local/opt' and re.fullmatch(r'codex-\d+\.\d+\.\d+', root.name)
            and binary == root / 'bin/codex'):
        return root
    return None


def default_codex():
    # Match the workstation's user command first. Never search the repository or browser input.
    for directory in (Path.home() / '.local/bin', Path('/usr/local/bin'), Path('/usr/bin')):
        binary = directory / 'codex'
        if not binary.is_file() or not os.access(binary, os.X_OK):
            continue
        target = binary.resolve(strict=True)
        if target != binary:
            root = codex_bundle(target)
            if (not root or binary != Path.home() / '.local/bin/codex' or
                    not (root / 'codex-package.json').is_file() or
                    any(p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o022 for p in (root, target.parent))):
                raise ValueError('Invalid Codex package')
        if target.stat().st_uid not in (0, os.getuid()) or target.stat().st_mode & 0o022:
            raise ValueError('Untrusted Codex installation')
        return target
    raise FileNotFoundError('Codex CLI not installed')


def launch(home, executor):
    project = Path.cwd()
    env = dict(HOME=str(home), TMPDIR=str(home / 'tmp'), LANG='C.UTF-8', TERM='xterm-256color',
               COLORTERM='truecolor', PATH='/usr/local/bin:/usr/bin:/bin')
    env.update(local_proxy())
    if executor == 'shell':
        binary = Path('/usr/bin/bash')
        # Keep the project shell under the same filesystem policy, without the user's dotfiles.
        confine(project, home, Path('/usr'))
        args = ['--noprofile', '--norc', '-i']
    elif executor == 'codex':
        binary = default_codex()
        user = Path.home()
        settings = user / '.codex'
        settings.mkdir(mode=0o700, exist_ok=True)
        if settings.resolve() != settings or settings.stat().st_uid != os.getuid():
            raise ValueError('Invalid Codex directory')
        env.update(HOME=str(user), CODEX_HOME=str(settings), PATH=str(binary.parent) + ':' + env['PATH'])
        bundle = codex_bundle(binary)
        if bundle:
            env['PATH'] = str(bundle / 'codex-path') + ':' + env['PATH']
        confine(project, home / 'tmp', bundle or binary, settings)
        # Keep project write boundaries and approvals, leave model and sign-in to the CLI.
        args = ['-s', 'workspace-write', '-a', 'on-request', '--cd', str(project)]
    else:
        tools = Path.home() / '.local/share/xdocker-terminal/executors' / executor
        binary = tools / EXECUTABLES[executor]
        env['PATH'] = str(binary.parent) + ':/usr/bin:/bin'
        confine(project, home, tools)
        args = []
    os.execve(binary, [str(binary), *args], env)


if __name__ == '__main__':
    launch(Path(sys.argv[1]), sys.argv[2])
