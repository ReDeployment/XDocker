"""Interactive workstation adapter for registered projects. Local Unix socket only."""
import asyncio
import fcntl
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import termios

HERE = Path(__file__).resolve().parent
SCREEN = '/usr/bin/screen'

# Start screen in a new controlling tty without executing shell startup commands in the adapter.
if __name__ == '__main__' and sys.argv[1:2] == ['--screen']:
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.execv(SCREEN, [SCREEN, *sys.argv[2:]])

sys.path.insert(0, str(HERE))
from aiohttp import web
from server import CORE, EXECUTABLES, ID, profile_name, run_pty
from stations import NAME, private_config

ROOT = Path.home() / '.config/xdocker-terminal'
CONFIG = ROOT / 'station.json'
SOCKET = ROOT / 'station.sock'
SEARCH = str(Path.home() / '.local/bin') + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin'
PROGRAMS = {'shell': '/bin/zsh', 'codex': 'codex', 'claude': 'claude', 'gemini': 'gemini', 'opencode': 'opencode'}


def mapping(config, data):
    key = data['id']
    if (config['station'] == 'local' or not NAME.fullmatch(config['station'])
            or config['station'] != data['station'] or not ID.fullmatch(key)):
        raise ValueError
    row = config['projects'][key]
    path = Path(row['path'])
    if (not isinstance(row['source'], str) or row['source'] != data['source']
            or not path.is_absolute() or not path.is_dir()
            or path == Path.home() or path == Path('/') or path.resolve(strict=True) != path):
        raise ValueError
    if data['source'] == CORE and row.get('entry') != 'remote.sh':
        raise ValueError
    if row.get('entry') == 'remote.sh':
        entry = path / 'remote.sh'
        if entry.is_symlink() or not entry.is_file() or not os.access(entry, os.X_OK):
            raise ValueError
    elif row.get('entry') or not (path / '.git').is_dir() or (path / '.git').is_symlink():
        raise ValueError
    programs = {}
    for name in row['executors']:
        binary = shutil.which(PROGRAMS[name], path=SEARCH)
        if binary:
            target = Path(binary).resolve(strict=True)
            if target.stat().st_uid in (0, os.getuid()) and not target.stat().st_mode & 0o022:
                programs[name] = binary
    return path, programs, row.get('entry', '')


def screen_state(prefix, engine):
    result = subprocess.run([SCREEN, '-ls', prefix], capture_output=True, timeout=4,
                            env={**os.environ, 'LC_ALL': 'C'}, text=True)
    listing = result.stdout + result.stderr
    found = re.findall(r'(\d+\.' + re.escape(prefix) + r'-([a-z]+))\s+\(([^)]+)\)', listing)
    if not found and ('No Sockets' in listing or 'No screen session' in listing or 'No matching' in listing):
        return 'interactive', None
    if len(found) != 1:
        return 'busy', None
    identifier, current, state = found[0]
    if current != engine:
        return 'occupied', None
    return ('start', identifier) if state == 'Detached' else ('busy', None)


async def consent(key, path, engine, action):
    verb = '恢复' if action == 'resume' else '打开'
    message = (f'允许 XDocker {verb} {engine}？\n项目 {key}\n目录 {path}\n'
               '对方可以使用你的本机账号操作终端。仅允许你刚才在管理页发起的请求。')
    script = '''on run argv
        set reply to display dialog (item 1 of argv) with title "XDocker" buttons {"取消", "允许本次连接"} default button "取消" cancel button "取消" giving up after 45
        if gave up of reply then return "no"
        return button returned of reply
    end run'''
    proc = await asyncio.create_subprocess_exec('/usr/bin/osascript', '-e', script, message,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 50)
        return proc.returncode == 0 and out.decode().strip() == '允许本次连接'
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def terminal(request):
    ws = web.WebSocketResponse(max_msg_size=32768, heartbeat=20, compress=False)
    await ws.prepare(request)
    try:
        data = await ws.receive_json(timeout=6)
        if set(data) != {'id','station','source','action','executor','cols','rows'}:
            raise ValueError
        key, engine, action = data['id'], data['executor'], data['action']
        if engine not in EXECUTABLES or action not in ('status', 'open', 'resume'):
            raise ValueError
        path, programs, entry = mapping(private_config(CONFIG), data)
        prefix = 'xd-' + profile_name(key, path)
        state, existing = await asyncio.to_thread(screen_state, prefix, engine)
        if prefix in request.app['active']:
            state = 'busy'
        elif engine not in programs:
            state = 'unavailable'
        if action == 'status' or (action, state) not in (('open', 'interactive'), ('resume', 'start')):
            await ws.send_json(dict(state=state, executors=list(programs), directory=str(path), entry=entry))
            return ws
        request.app['active'].add(prefix)
        try:
            await ws.send_json({'state': 'approval'})
            if not await consent(key, path, engine, action):
                await ws.send_json({'state': 'declined'})
                return ws
            if (mapping(private_config(CONFIG), data) != (path, programs, entry)
                    or 'xd-' + profile_name(key, path) != prefix or
                    await asyncio.to_thread(screen_state, prefix, engine) != (state, existing)):
                raise ValueError
            # Discard disconnected requests or any input queued before approval.
            try:
                await asyncio.wait_for(ws.receive(), .08)
                return ws
            except asyncio.TimeoutError:
                pass
            args = ['-r', existing] if existing else [
                '-c', '/dev/null', '-S', prefix + '-' + engine, programs[engine]]
            if engine == 'shell' and not existing:
                args.append('-l')
            env = dict(HOME=str(Path.home()), USER=os.environ['USER'], SHELL='/bin/zsh',
                       PATH=SEARCH, TERM='xterm-256color', LANG='en_US.UTF-8', COLORTERM='truecolor')
            await run_pty(ws, path, data, [sys.executable, '-IB', str(HERE / 'station_agent.py'),
                                         '--screen', *args], env)
            await ws.send_json({'state': 'ended'})
        finally:
            request.app['active'].discard(prefix)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        if not ws.closed:
            await ws.send_json({'state': 'unmapped'})
    finally:
        await ws.close()
    return ws


if __name__ == '__main__':
    if sys.platform != 'darwin' or not os.access(SCREEN, os.X_OK):
        raise SystemExit('Requires macOS and screen')
    os.umask(0o077)
    if ROOT.resolve() != ROOT or ROOT.stat().st_uid != os.getuid() or ROOT.stat().st_mode & 0o077:
        raise SystemExit('Private station directory required')
    private_config(CONFIG)
    lock = (ROOT / 'agent.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    app = web.Application()
    app['active'] = set()
    app.router.add_get('/terminal', terminal, allow_head=False)
    web.run_app(app, path=str(SOCKET), access_log=None)
