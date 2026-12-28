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
import runner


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
    # A private fixture stands in for the workstation user's native command.
    user = tmp / 'operator'
    cli = user / '.local/bin/codex'
    cli.parent.mkdir(parents=True)
    cli.write_text("""#!/bin/sh
set -eu
test "$CODEX_HOME" = "$HOME/.codex"
test "$PWD" = "$6"
test "$#" -eq 6
test -d "$TMPDIR"
echo fixture >> "$CODEX_HOME/seen"
echo fixture > "$TMPDIR/started"
if (echo fixture > "$HOME/outside") 2>/dev/null; then exit 1; fi
""")
    cli.chmod(0o700)
    with patch.object(Path, 'home', return_value=user), patch.object(s, 'ROOT', tmp / 'terminal'):
        assert 'codex' in s.available() and runner.default_codex() == cli
        a = s.profile('court', path)
        b = s.profile('other', path)
        assert s.tmux(a) != s.tmux(b)
        assert not (a / '.codex').exists() and not (b / '.codex').exists()
        with patch.object(runner, 'confine') as restrict, patch.object(os, 'execve') as execute:
            for folder in (a, b):
                runner.launch(folder, 'codex')
                binary, args, env = execute.call_args.args
                assert binary == cli and env['HOME'] == str(user)
                assert env['CODEX_HOME'] == str(user / '.codex')
                assert env['TMPDIR'] == str(folder / 'tmp')
                assert args == [str(cli), '-s','workspace-write','-a','on-request','--cd',str(Path.cwd())]
                restrict.assert_called_with(Path.cwd(), folder / 'tmp', cli, user / '.codex')
        # Execute the launcher against only the temporary user and project.
        for folder in (a, b):
            subprocess.run(s.runner(folder, 'codex'), cwd=path, check=True, timeout=8,
                           env={'HOME': str(user), 'PATH': '/usr/bin:/bin'})
            assert (folder / 'tmp/started').read_text().strip() == 'fixture'
        assert (user / '.codex/seen').read_text().splitlines() == ['fixture', 'fixture']
        assert not (user / 'outside').exists()
        cli.chmod(0o722)
        assert 'codex' not in s.available()
        cli.chmod(0o700)
        bundle = user / '.local/opt/codex-0.180.0'
        (bundle / 'bin').mkdir(parents=True)
        bundle.chmod(0o700)
        (bundle / 'bin').chmod(0o700)
        target = bundle / 'bin/codex'
        cli.rename(target)
        cli.symlink_to(target)
        assert 'codex' not in s.available()
        (bundle / 'codex-package.json').write_text('{}')
        assert 'codex' in s.available() and runner.default_codex() == target
        subprocess.run(s.runner(a, 'codex'), cwd=path, check=True, timeout=8,
                       env={'HOME': str(user), 'PATH': '/usr/bin:/bin'})
        cli.unlink()
        cli.symlink_to('/bin/false')
        assert 'codex' not in s.available()
    with patch.object(s, 'default_codex', side_effect=FileNotFoundError):
        assert 'codex' not in s.available()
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
    assert s.state(home,path) == 'interactive'
    print('workstation CLI and project session checks OK')
    script = "import sys;sys.path.insert(0,sys.argv[1]);from runner import confine;from pathlib import Path;confine(Path.cwd(),Path(sys.argv[2]),Path('/usr'));open('/etc/resolv.conf').close();Path('probe').touch();Path('../outside').touch()"
    probe = s.query([sys.executable,'-IB','-c',script,str(s.HERE),str(home)],path)
    assert probe.returncode and (path/'probe').exists() and not (tmp/'outside').exists()
    print('write scope OK')
    with patch.object(s, 'runner', return_value=['/usr/bin/python3','-u','-c',
                    'import time; print("fixture-loaded"); time.sleep(45)']):
        try:
            for action in ('open', 'resume'):
                socket = Socket()
                data = dict(session='codex',cols=95,rows=26)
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
