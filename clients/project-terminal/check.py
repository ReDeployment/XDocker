"""Home isolated checks. No external calls, real login, model requests or server ports."""
import asyncio
from pathlib import Path
import os
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server as s


class Socket:
    def __init__(self):
        self.data = bytearray()
        self.detach = asyncio.Event()

    async def send_json(self, data):
        assert data['state'] == 'connected'

    async def send_bytes(self, data):
        self.data.extend(data)
        if b'fixture-loaded' in self.data:
            self.detach.set()

    async def __aiter__(self):
        await self.detach.wait()
        if False:
            yield None


async def main(tmp):
    path = tmp / 'repo'
    path.mkdir()
    (path / '.git').mkdir()
    home = tmp / 'profile'
    for child in ('.codex','tmp'):
        (home / child).mkdir(parents=True)
    s.RUNTIME = tmp
    for host, origin in [('other','http://other'), (s.HOST,'http://other')]:
        try:
            await s.handle(SimpleNamespace(host=host, headers={'Origin': origin}))
        except s.web.HTTPForbidden:
            continue
        raise AssertionError('untrusted origin')
    for request in [{}, {'cols':0,'rows':1}, {'cols':3000,'rows':22}]:
        try:
            s.resize(-1, request)
        except (KeyError, ValueError):
            continue
        raise AssertionError('bad dimensions')
    assert s.state(home,path) == 'signed-out'
    print('Codex login status OK')
    script = "import sys;sys.path.insert(0,sys.argv[1]);from runner import confine;from pathlib import Path;confine(Path.cwd(),Path(sys.argv[2]),Path('/usr'));Path('probe').touch();Path('../outside').touch()"
    probe = s.query([sys.executable,'-IB','-c',script,str(s.HERE),str(home)],path)
    assert probe.returncode and (path/'probe').exists() and not (tmp/'outside').exists()
    print('write scope OK')
    with patch.object(s, 'runner', return_value=['/usr/bin/python3','-u','-c',
                    'import time; print("fixture-loaded"); time.sleep(45)']):
        try:
            for action in ('start', 'resume'):
                socket = Socket()
                data = dict(session='start',cols=95,rows=26,prompt='only data')
                try:
                    await asyncio.wait_for(s.attach(socket,home,path,data,action), 6)
                finally:
                    print(action, bytes(socket.data[:130]))
                assert b'fixture-loaded' in socket.data
                assert s.state(home,path)=='start'
        finally:
            s.query([*s.tmux(home),'kill-server'],path)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as td:
        asyncio.run(main(Path(td)))
