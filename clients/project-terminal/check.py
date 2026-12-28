"""Home isolated checks. No external calls, real login, model requests or server ports."""
import asyncio
from pathlib import Path
import os
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from unittest import TestCase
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
    path = tmp / 'workspace' / 'repo'
    path.mkdir(parents=True)
    (path / '.git').mkdir()
    home = tmp / 'profile'
    for child in ('.codex','tmp'):
        (home / child).mkdir(parents=True)
    s.RUNTIME = tmp
    case = TestCase()
    row = dict(id='powerx-home', enabled=True, delivery='image', directory='/deployment')
    info = dict(state='valid', linked=True, source=str(path))
    members = {'powerx-home':'team'}
    listing = dict(operations_enabled=True, project_groups=[row], assessment=dict(paths={'powerx-home':info}),
                   identity=dict(org=dict(members=members)))
    with patch.object(s,'WORKSPACE',tmp), patch.object(s,'CORE',str(path)):
        assert s.project_root(listing,'powerx-home') == path
        for obj, key, value in [(info,'linked',False),(row,'enabled',False),
                                (members,'powerx-home','_none'), (listing,'operations_enabled',False),
                                (info,'state','unavailable'),(info,'source','/some/other/repo')]:
            with patch.dict(obj,{key:value}), case.assertRaises(ValueError):
                s.project_root(listing,'powerx-home')
        with patch.dict(row,delivery='source',directory=str(path)):
            assert s.project_root(listing,'powerx-home') == path
            alias = path.parent / 'alias'
            alias.symlink_to(path)
            with patch.dict(row,directory=str(alias)), patch.dict(info,source=str(alias)), case.assertRaises(ValueError):
                s.project_root(listing,'powerx-home')
    with patch.object(s,'admin',AsyncMock(return_value={'csrf':'fixture'})):
        await s.validate(None,'fixture')
        with case.assertRaises(PermissionError):
            await s.validate(None,'')
    with patch.object(s,'admin',AsyncMock(side_effect=PermissionError)), case.assertRaises(PermissionError):
        await s.validate(None,'fixture')
    print('registration, scope and login checks OK')
    for host, origin in [('example.test',''), ('example.test','http://other')]:
        try:
            await s.handle(SimpleNamespace(method='GET',host=host, headers={'Origin': origin}))
        except s.web.HTTPForbidden:
            continue
        raise AssertionError('untrusted origin')
    for request in [{}, {'cols':0,'rows':1}, {'cols':3000,'rows':22}]:
        try:
            s.resize(-1, request)
        except (KeyError, ValueError):
            continue
        raise AssertionError('bad dimensions')
    with patch.dict(os.environ, XDOCKER_TERMINAL_HTTPS_PROXY='http://127.0.0.1:8888'):
        assert s.local_proxy()['HTTPS_PROXY'] == 'http://127.0.0.1:8888'
    for bad in ('http://x@localhost:8080', 'http://example.org:8080', 'http://127.0.0.1:65536'):
        with patch.dict(os.environ, XDOCKER_TERMINAL_HTTPS_PROXY=bad), case.assertRaises(ValueError):
            s.local_proxy()
    assert 'codex' in s.available()
    with case.assertRaises(ValueError):
        s.installation('../bad')
    with patch.object(s, 'ROOT', tmp):
        assert 'claude' not in s.available()
        binary = s.installation('claude') / 'bin/claude'
        binary.parent.mkdir(parents=True)
        binary.symlink_to('/bin/false')
        assert 'claude' not in s.available()
        binary.unlink()
        binary.touch(mode=0o700)
        assert 'claude' in s.available()
        assert s.state(home, path, 'claude') == 'interactive'
    assert s.state(home,path) == 'signed-out'
    print('Codex login status OK')
    script = "import sys;sys.path.insert(0,sys.argv[1]);from runner import confine;from pathlib import Path;confine(Path.cwd(),Path(sys.argv[2]),Path('/usr'));open('/etc/resolv.conf').close();Path('probe').touch();Path('../outside').touch()"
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
                assert s.state(home,path,'claude')=='occupied'
        finally:
            s.query([*s.tmux(home),'kill-server'],path)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as td:
        asyncio.run(main(Path(td)))
