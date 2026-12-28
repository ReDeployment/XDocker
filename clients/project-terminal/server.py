"""SSH-only companion to native XDocker. No listening TCP port on the workstation."""
import asyncio
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import termios
import tempfile

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, WSMsgType, web

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / '.local/share/xdocker-terminal'
TOOLS = ROOT / 'node_modules/@openai/codex-linux-x64'
RUNTIME = Path('/run/user') / str(os.getuid()) / 'xdocker-terminal'
HOST = '127.0.0.1:19080'
ORIGIN = 'http://' + HOST
ADMIN = 'http://127.0.0.1:19081'
ASSETS = {'xterm.js': 'xterm/lib/xterm.js', 'xterm.css': 'xterm/css/xterm.css',
          'fit.js': 'addon-fit/lib/addon-fit.js'}
ID = re.compile('[a-z0-9]+(?:-[a-z0-9]+)*')
WORKSPACE = Path('/data/workspace')
CORE = '/data/workspace/X/PowerX/Core/PowerX'


def project_root(data, key):
    if not data.get('operations_enabled') or not ID.fullmatch(key):
        raise ValueError
    row, = (p for p in data['project_groups'] if p['id'] == key)
    info = data['assessment']['paths'][key]
    group = data['identity']['org']['members'].get(key)
    if (not row.get('enabled') or info['state'] != 'valid' or info.get('nameConflict')
            or not group or group == '_none'):
        raise ValueError
    path = Path(info.get('source') or info['path'])
    if row['delivery'] == 'image':
        if key not in ('powerx', 'powerx-home') or str(path) != CORE or not info.get('linked'):
            raise ValueError
    elif row['delivery'] != 'source' or str(path) != row['directory']:
        raise ValueError
    if (not path.is_relative_to(WORKSPACE) or len(path.parts) < len(WORKSPACE.parts) + 2 or path.resolve(strict=True) != path
            or not (path / '.git').is_dir() or (path / '.git').is_symlink()
            or path.is_relative_to(HERE.parents[1]) or HERE.is_relative_to(path)):
        raise ValueError
    return path


def profile_name(key, path):
    stat = path.stat()
    scope = hashlib.sha256(f'{key}:{path}:{stat.st_dev}:{stat.st_ino}'.encode()).hexdigest()[:24]
    return scope


def write_private(path, content):
    # Replace the directory entry, never follow a file left by a previous CLI.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(content)
    os.replace(temp.name, path)


def profile(key, path):
    home = ROOT / 'profiles' / profile_name(key, path)
    for p in (home, home / '.codex', home / 'tmp'):
        p.mkdir(mode=0o700, parents=True, exist_ok=True)
        if p.resolve() != p or p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077:
            raise ValueError
    rules = Path.home() / '.codex/AGENTS.md'
    if rules.is_file():
        write_private(home / '.codex/AGENTS.md', rules.read_bytes())
    return home


def runner(home, action):
    return ['/usr/bin/python3', '-IB', str(HERE / 'runner.py'), str(TOOLS), str(home), action]


def tmux(home):
    return ['/usr/bin/tmux', '-S', str(RUNTIME / (home.name + '.sock')), '-f', str(HERE / 'tmux.conf')]


def query(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=8, text=True)


def state(home, path):
    current = query([*tmux(home), 'list-sessions', '-F', '#{session_name}'], path)
    session = current.stdout.strip()
    if session in ('login', 'start'):
        return session
    if session or current.returncode == 0:
        raise ValueError
    result = query(runner(home, 'status'), path)
    if result.returncode and (result.returncode != 1 or 'Not logged in' not in result.stderr + result.stdout):
        raise ValueError
    return 'ready' if result.returncode == 0 else 'signed-out'


def resize(fd, data):
    cols, rows = data['cols'], data['rows']
    if type(cols) != int or type(rows) != int or not (12 <= cols <= 400 and 4 <= rows <= 150):
        raise ValueError
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))


async def relay(ws, master):
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    while True:
        loop.add_reader(master, ready.set)
        try:
            await ready.wait()
        finally:
            loop.remove_reader(master)
        ready.clear()
        try:
            chunk = os.read(master, 16384)
        except BlockingIOError:
            continue
        except OSError:
            break
        if not chunk:
            break
        await ws.send_bytes(chunk)


async def keyboard(ws, master):
    async for packet in ws:
        if packet.type == WSMsgType.TEXT:
            resize(master, json.loads(packet.data))
        elif packet.type == WSMsgType.BINARY:
            buf = memoryview(packet.data)
            while buf:
                try:
                    buf = buf[os.write(master, buf):]
                except BlockingIOError:
                    await asyncio.sleep(.01)
        else:
            break


async def attach(ws, home, path, data, action):
    master, slave = os.openpty()
    proc = None
    tasks = []
    try:
        resize(master, data)
        os.set_blocking(master, False)
        cmd = tmux(home)
        if action == 'resume':
            cmd += ['attach-session', '-t', '=' + data['session']]
        else:
            cmd += ['new-session', '-s', action, '-c', str(path), *runner(home, action)]
            if action == 'start':
                prompt = data['prompt']
                if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 24576 or '\0' in prompt:
                    raise ValueError
                write_private(home / 'prompt.txt', prompt.encode())
                cmd += ['prompt']
        # tmux needs a controlling tty. Only the tmux client is tied to the WebSocket.
        proc = await asyncio.create_subprocess_exec(
            '/usr/bin/setsid', '--ctty', *cmd, stdin=slave, stdout=slave, stderr=slave, cwd=path,
            env=dict(HOME=str(home), TERM='xterm-256color', LANG='C.UTF-8', PATH='/usr/bin:/bin'))
        os.close(slave)
        slave = None
        await ws.send_json({'state': 'connected'})
        tasks = [asyncio.create_task(c) for c in (keyboard(ws, master), relay(ws, master))]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if slave is not None:
            os.close(slave)
        os.close(master)
        if proc:
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        (home / 'prompt.txt').unlink(missing_ok=True)


async def admin(request, route):
    async with request.app['http'].get(ADMIN + '/api/' + route, allow_redirects=False,
            headers={'Host': HOST, 'Cookie': request.headers.get('Cookie', '')}) as response:
        if response.status != 200:
            raise PermissionError
        return await response.json()


async def validate(request, csrf):
    if not isinstance(csrf, str) or not hmac.compare_digest((await admin(request, 'session'))['csrf'], csrf):
        raise PermissionError


async def monitor(request, ws, data, home, path):
    while True:
        await asyncio.sleep(15)
        await validate(request, data['csrf'])
        fresh = project_root(await admin(request, 'service-hub?links=1&assessment=1'), data['id'])
        if fresh != path or profile_name(data['id'], fresh) != home.name:
            raise PermissionError


async def terminal(request):
    if request.headers.get('Origin') != ORIGIN or request.method != 'GET':
        raise web.HTTPForbidden()
    await admin(request, 'session')
    ws = web.WebSocketResponse(max_msg_size=32768, heartbeat=20, compress=False)
    await ws.prepare(request)
    try:
        data = await ws.receive_json(timeout=8)
        await validate(request, data['csrf'])
        key, action = data['id'], data['action']
        path = project_root(await admin(request, 'service-hub?links=1&assessment=1'), key)
        if data['source'] != str(path):
            raise ValueError
        home = ROOT / 'profiles' / profile_name(key, path)
        if home in request.app['busy']:
            await ws.send_json({'state': 'busy'})
        else:
            request.app['busy'].add(home)
            try:
                if profile(key, path) != home:
                    raise ValueError
                session = await asyncio.to_thread(state, home, path)
                if action == 'status':
                    await ws.send_json({'state': session})
                elif ((action == 'login' and session == 'signed-out') or
                      (action == 'start' and session == 'ready') or
                      (action == 'resume' and session in ('login', 'start'))):
                    data['session'] = session
                    async with asyncio.TaskGroup() as group:
                        watch = group.create_task(monitor(request, ws, data, home, path))
                        try:
                            await attach(ws, home, path, data, action)
                        finally:
                            watch.cancel()
                    await ws.send_json({'state': 'ended'})
                else:
                    raise ValueError
            finally:
                request.app['busy'].discard(home)
    except Exception:
        await ws.close(code=1008, message=b'unavailable')
    finally:
        await ws.close()
    return ws


async def handle(request):
    if request.host != HOST or request.headers.get('Origin', ORIGIN) != ORIGIN:
        raise web.HTTPForbidden()
    if request.path == '/terminal/socket':
        try:
            return await terminal(request)
        except PermissionError:
            raise web.HTTPForbidden()
    if request.path.startswith('/terminal/'):
        asset = ASSETS.get(request.path[10:])
        if not asset:
            raise web.HTTPNotFound()
        return web.FileResponse(ROOT / 'node_modules/@xterm' / asset, headers={'X-Content-Type-Options':'nosniff'})
    if not request.raw_path.startswith('/') or request.raw_path.startswith('//'):
        raise web.HTTPForbidden()
    if request.method not in ('GET', 'POST', 'HEAD') or not (
            request.path in ('/', '/healthz') or request.path.startswith(('/api/', '/assets/'))):
        raise web.HTTPNotFound()
    # Fixed upstream only. Native Admin still checks its own login, origin and CSRF.
    headers = {k: request.headers[k] for k in ('Cookie', 'Origin', 'Content-Type', 'X-CSRF-Token', 'Accept')
               if k in request.headers}
    headers['Host'] = HOST
    async with request.app['http'].request(request.method, ADMIN + request.raw_path,
            data=await request.read(), headers=headers, allow_redirects=False) as resp:
        out = {k: v for k,v in resp.headers.items() if k.lower() in {
            'content-type','cache-control','set-cookie','content-security-policy','x-frame-options',
            'referrer-policy','x-content-type-options','content-disposition','retry-after'}}
        if 'Content-Security-Policy' in out:
            out['Content-Security-Policy'] = out['Content-Security-Policy'].replace(
                "connect-src 'self'", "connect-src 'self' ws://" + HOST).replace(
                "style-src 'self'", "style-src 'self' 'unsafe-inline'")  # xterm's generated theme
        return web.Response(status=resp.status, body=await resp.read(), headers=out)


async def client(app):
    async with ClientSession(cookie_jar=DummyCookieJar(), timeout=ClientTimeout(total=45)) as session:
        app['http'] = session
        yield


def application():
    app = web.Application(client_max_size=8192)
    app['busy'] = set()
    app.cleanup_ctx.append(client)
    app.router.add_route('*', '/{tail:.*}', handle)
    return app


if __name__ == '__main__':
    os.umask(0o077)
    web.run_app(application(), path=str(RUNTIME / 'console.sock'), access_log=None)
