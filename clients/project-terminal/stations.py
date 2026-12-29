"""Private, explicitly registered workstations. No addresses or commands from the page."""
import asyncio
import json
import os
from pathlib import Path
import re
import stat

from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector, WSMsgType

STATIONS = Path('/run/user') / str(os.getuid()) / 'xdocker-stations'
NAME = re.compile(r'[a-z][a-z0-9-]{0,30}')


def private_config(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'r') as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Expected private configuration')
        return json.load(src)


def locations(root):
    fallback = {'local': '当前工作站'}, 'local'
    try:
        config = private_config(root / 'stations.json')
        nodes = config['stations']
        default = config.get('default', 'local')
        if ('local' not in nodes or default not in nodes or not isinstance(nodes, dict)
                or any(not NAME.fullmatch(k) or not isinstance(v, str) or not 1 <= len(v.strip()) <= 40
                       for k, v in nodes.items())):
            raise ValueError
        return nodes, default
    except FileNotFoundError:
        return fallback


def station_socket(name):
    if not NAME.fullmatch(name) or name == 'local':
        raise ValueError
    path = STATIONS / (name + '.sock')
    if STATIONS.resolve() != STATIONS or path.resolve() != path:
        raise ValueError
    info = STATIONS.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077 or not path.is_socket() or path.stat().st_uid != os.getuid():
        raise PermissionError
    return path


async def pipe(source, target):
    async for packet in source:
        if packet.type == WSMsgType.BINARY:
            await target.send_bytes(packet.data)
        elif packet.type == WSMsgType.TEXT:
            await target.send_str(packet.data)
        else:
            break


async def remote_terminal(ws, name, key, source, executor, action, data):
    if action not in ('status', 'open', 'resume', 'resume-screen'):
        raise ValueError
    # Neither admin cookies nor the original request (including CSRF) cross workstations.
    hello = dict(station=name, id=key, source=str(source), executor=executor, action=action,
                 cols=data['cols'], rows=data['rows'])
    try:
        connector = UnixConnector(path=str(station_socket(name)))
        async with ClientSession(connector=connector, timeout=ClientTimeout(total=None, connect=5)) as client:
            async with client.ws_connect('http://localhost/terminal', heartbeat=20, max_msg_size=32768) as peer:
                await peer.send_json(hello)
                tasks = [asyncio.create_task(pipe(ws, peer)), asyncio.create_task(pipe(peer, ws))]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
    except (OSError, ClientError, asyncio.TimeoutError):
        if not ws.closed:
            await ws.send_json({'state': 'offline'})
