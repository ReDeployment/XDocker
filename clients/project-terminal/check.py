"""Home isolated checks. No external calls, real login, model requests or server ports."""
import asyncio
from itertools import product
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
import json
import stations
import station_agent as agent
import check_rgb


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


async def check_stations(tmp, path):
    case = TestCase()
    assert stations.locations(tmp)[1] == 'local'
    config = tmp / 'stations.json'
    config.write_text(json.dumps(dict(stations={'local':'Ubuntu','mac':'Mac'},default='mac')))
    config.chmod(0o600)
    assert stations.locations(tmp)[1] == 'mac'
    config.chmod(0o644)
    with case.assertRaises(ValueError):
        stations.locations(tmp)
    config.chmod(0o600)
    config.write_text(json.dumps(dict(stations={'local':'Ubuntu','../mac':'Mac'})))
    with case.assertRaises(ValueError):
        stations.locations(tmp)
    row = dict(path=str(path), source='/data/workspace/test/court', executors=['codex','shell'])
    data = dict(id='court', station='mac', source=row['source'], executor='shell', action='status',
                cols=88, rows=26)
    table = dict(station='mac', projects={'court':row})
    assert agent.mapping(table, data)[0] == path
    for wrong in ({'source':'/wrong'}, {'station':'other'}, {'id':'../court'}):
        with case.assertRaises(ValueError):
            agent.mapping(table, {**data, **wrong})
    with patch.dict(row, entry='remote.sh'):
        with case.assertRaises(ValueError):
            agent.mapping(table, data)
        (path / 'remote.sh').touch(mode=0o700)
        assert agent.mapping(table, data)[2] == 'remote.sh'
    with patch.object(stations, 'STATIONS', tmp):
        with case.assertRaises(ValueError):
            stations.station_socket('../mac')
        result = SimpleNamespace(closed=False, send_json=AsyncMock())
        await stations.remote_terminal(result,'mac','court',path,'shell','status',data)
        result.send_json.assert_awaited_once_with({'state':'offline'})
    for text, expected in [('No Sockets found in /tmp','interactive'),
                           ('123.xd-test-shell (Detached)','start'),
                           ('123.xd-test-shell (Attached)','busy'),
                           ('123.xd-test-codex (Detached)','occupied')]:
        with patch.object(agent.subprocess, 'run', return_value=SimpleNamespace(stdout=text,stderr='')):
            assert agent.screen_state('xd-test','shell')[0] == expected
    for output, code, result in [(b'allowed\n', 0, 'allowed'), (b'allowed\n', 1, 'approval-error'),
                                 (b'expired\n', 0, 'expired'), (b'declined\n', 0, 'declined'),
                                 (b'unexpected', 0, 'approval-error')]:
        proc = SimpleNamespace(returncode=code, communicate=AsyncMock(return_value=(output, None)))
        with patch.object(asyncio, 'create_subprocess_exec', AsyncMock(return_value=proc)):
            assert await agent.consent('court', path, 'shell', 'resume') == result

    # A closing peer or early input must cancel the outstanding prompt.
    stopped = asyncio.Event()
    async def waiting(*args):
        try:
            await asyncio.Future()
        finally:
            stopped.set()
    with patch.object(agent, 'consent', waiting):
        sock = SimpleNamespace(send_json=AsyncMock(), receive=AsyncMock(return_value=b'unapproved'), closed=False)
        assert not await agent.confirm_connection(sock, 'court', path, 'shell', 'resume')
        assert stopped.is_set()

    async def receive():
        await asyncio.Future()

    for action, result in product(('open', 'resume', 'resume-screen'), ('declined', 'expired', 'approval-error', 'allowed')):
        allowed = result == 'allowed'
        session = ('interactive' if action == 'open' else 'start', '123.xd-test-shell', '/usr/bin/tmux')
        incoming = [{**data, 'action':'open' if action == 'open' else 'resume'}]
        if action != 'open':
            incoming.append({'session':'screen' if action == 'resume-screen' else 'tmux'})
        sock = SimpleNamespace(prepare=AsyncMock(), receive_json=AsyncMock(side_effect=incoming),
                               send_json=AsyncMock(), receive=AsyncMock(side_effect=receive),
                               closed=False, close=AsyncMock())
        request = SimpleNamespace(app={'active':set()})
        with patch.object(agent.web,'WebSocketResponse',return_value=sock), \
             patch.object(agent,'private_config',return_value=table), \
             patch.object(agent,'session_state',return_value=session), \
             patch.object(agent,'consent',AsyncMock(return_value=result)), \
             patch.object(agent,'run_pty',AsyncMock()) as start, \
             patch.object(agent.shutil,'which',return_value='/usr/bin/false'):
            await agent.terminal(request)
            assert not request.app['active']
            assert start.await_count == int(allowed)
            messages = [call.args[0] for call in sock.send_json.await_args_list]
            if action != 'open':
                assert messages.pop(0) == {'state':'select-session'}
            assert messages[0] == {'state':'approval','seconds':120}
            if allowed:
                assert start.await_args.args[1] == path
                cmd = start.await_args.args[3]
                if action == 'resume-screen':
                    assert cmd[-3:] == [agent.SCREEN, '-r', session[1]]
                elif action == 'resume':
                    assert cmd[-3:] == ['attach-session', '-t', '=shell']
                else:
                    assert cmd[-4:] == ['/usr/bin/env', 'COLORTERM=truecolor', '/usr/bin/false', '-l']
            else:
                assert sock.send_json.await_args.args[0]['state'] == result
    print('station selection, project mapping, session and local consent checks OK')


def check_master_launch():
    timeout = b'Error: account/read failed: workspace routing discovery timed out'
    args = ['/fixture/codex', '-c', 'test']
    for exits, output, expected in [([0], b'', 0), ([1], b'other error', 1), ([130], timeout, 130),
                                    ([1, 0], timeout, 0), ([1, 1], timeout, 1)]:
        with patch.dict(os.environ, TMUX_PANE='%1'), patch.object(agent.subprocess, 'Popen') as start, \
                patch.object(agent.subprocess, 'run', return_value=SimpleNamespace(stdout=output)), \
                patch.object(agent.time, 'sleep'), patch.object(agent.termios, 'tcflush') as flush:
            start.return_value.wait.side_effect = exits
            assert agent.launch_master_codex('tmux', args) == expected
            assert start.call_count == len(exits) and flush.call_count == len(exits) - 1
            assert all(x.args == (args,) for x in start.call_args_list)


def check_mac_network():
    def settings(host='127.0.0.1', port='8111', enabled=1):
        return SimpleNamespace(stdout=f'  HTTPSEnable : {enabled}\n  HTTPSProxy : {host}\n  HTTPSPort : {port}\n')
    with patch.dict(os.environ, XDOCKER_TERMINAL_HTTPS_PROXY=''), \
            patch.object(sys, 'platform', 'darwin'), patch.object(agent.subprocess, 'run') as query:
        query.return_value = settings()
        env = agent.codex_network()
        assert env['HTTPS_PROXY'] == env['https_proxy'] == 'http://127.0.0.1:8111'
        assert 'localhost' in env['NO_PROXY']
        for invalid in [settings(enabled=0), settings('example.org'), settings('user@127.0.0.1'),
                        settings(port='0'), settings(port='65536'), settings(port='34/test')]:
            query.return_value = invalid
            assert not agent.codex_network()
        query.side_effect = subprocess.TimeoutExpired('scutil', 2)
        assert not agent.codex_network()
        with patch.dict(os.environ, XDOCKER_TERMINAL_HTTPS_PROXY='http://localhost:9999'):
            assert agent.codex_network()['HTTPS_PROXY'] == 'http://localhost:9999'


async def check_master(tmp, path):
    root = tmp / 'XDocker'
    root.mkdir(mode=0o700)
    (root / '.git').mkdir()
    (root / 'AGENT.md').touch()
    target = tmp / 'active-project.json'
    config = tmp / 'station-test.json'
    source = '/data/workspace/X/Court'
    config.write_text(json.dumps(dict(station='mac', projects={
        'court': dict(source=source, path=str(path), executors=['codex'])})))
    config.chmod(0o600)
    registration = tmp / 'master.json'
    registration.write_text(json.dumps(dict(station='mac', scope='home-registered', directory=str(root))))
    registration.chmod(0o600)

    async def wait():
        await asyncio.Future()

    async def call(op, state='interactive', project='court', consent='allowed', src=source,
                   engine='codex', drift=False, **selection):
        data = dict(id=project, station='mac', source=src, executor=engine, cols=90, rows=24,
                    action='status' if op == 'status' else 'resume')
        socket = SimpleNamespace(prepare=AsyncMock(), receive=AsyncMock(side_effect=wait),
            receive_json=AsyncMock(side_effect=[data, dict(session='master', action=op, **selection)]),
            send_json=AsyncMock(), close=AsyncMock(), closed=False)
        snapshot = (state, None, '/usr/bin/tmux')
        app = {'active': set()}
        with patch.object(agent.web, 'WebSocketResponse', return_value=socket), \
                patch.object(agent, 'session_state', side_effect=[
                    snapshot, ('busy', None, None) if drift else snapshot]), \
                patch.object(agent, 'consent', AsyncMock(return_value=consent)), \
                patch.object(agent, 'retained_lines', return_value=''), \
                patch.object(agent, 'run_pty', AsyncMock()) as start:
            await agent.terminal(SimpleNamespace(app=app))
            assert not app['active']
            reply = socket.send_json.await_args.args[0]
            if not start.await_count:
                return reply, []
            args = start.await_args.args
            assert args[1] == root and args[2] == data
            if engine in ('gemini', 'opencode'):
                assert args[4]['XDOCKER_MASTER_TARGET'] == str(agent.target_file(engine))
                if engine == 'opencode':
                    assert json.loads(args[4]['OPENCODE_CONFIG_CONTENT'])['instructions'] == [str(root/'GEMINI.md')]
            return reply, args[3]

    with patch.object(agent, 'ROOT', tmp), patch.object(agent, 'CONFIG', config), \
            patch.object(agent.shutil, 'which', return_value='/usr/bin/false'):
        reply, _ = await call('status')
        assert reply['master'] == dict(directory=str(root), state='interactive', executors=['codex'], toolChoice=True)
        assert not (await call('open', consent='denied'))[1]
        assert not (await call('open', engine='shell'))[1]
        assert not (await call('open', src=source + '/other'))[1]
        assert not (await call('open', project='other', src=source + '/../other'))[1]
        assert not target.exists()
        tools = tmp / 'test.toml'
        tools.write_text('[mcp_servers.chrome-devtools]\n[mcp_servers."openpencil-home"]\n'
                         '[plugins."browser@openai-bundled"]\n[mcp_servers.keep]\n')
        flags = agent.project_only_flags(tools)
        assert flags == ['-c', 'mcp_servers.chrome-devtools.enabled=false',
                         '-c', 'mcp_servers.openpencil-home.enabled=false',
                         '-c', 'plugins."browser@openai-bundled".enabled=false']
        with patch.object(agent, 'project_only_flags', return_value=flags):
            _, first = await call('open')
            assert flags[1] in first and flags[-1] in first
            assert flags[1] not in (await call('open', tools='full'))[1]
            assert not (await call('open', tools='unknown'))[1]
            assert not (await call('resume', 'start', tools='full'))[1]
            assert flags[1] not in agent.client_command('other', 'codex', 'codex', 'open', None, 'tmux')
        assert '--master-codex' in first
        assert 'new-session' in first and 'xdocker_project' in first[first.index('-c') + 1]
        assert target.stat().st_mode & 0o777 == 0o600
        assert json.loads(target.read_text())['mac'] == str(path)
        other = dict(project='other', src='/data/workspace/X/Other')
        reply, _ = await call('status', 'start', **other)
        assert reply['state'] == 'unmapped' and reply['master']['state'] == 'start'
        for options in (dict(state='busy'), dict(state='start', drift=True), dict(state='interactive')):
            assert not (await call('resume', **other, **options))[1]
            assert json.loads(target.read_text())['project'] == 'court'
        _, second = await call('resume', 'start', **other)
        assert 'attach-session' in second and first[first.index('-S')+1] == second[second.index('-S')+1]
        assert json.loads(target.read_text()) == dict(project='other', source=other['src'])
        assert not (await call('open', engine='claude', **other))[1]
        registration.write_text(json.dumps(dict(station='mac', scope='home-registered',
                                                directory=str(root), executors=list(agent.MASTER_TOOLS))))
        assert not (await call('open', engine='claude'))[1]  # mapped project still disallows it
        assert (await call('status', **other))[0]['master']['executors'] == ['codex', 'claude']
        (root/'GEMINI.md').touch()
        sockets = {first[first.index('-S')+1]}
        previous = target.read_bytes()
        for tool in ('claude', 'gemini', 'opencode'):
            reply, _ = await call('status', engine=tool, **other)
            assert reply['master']['executors'] == list(agent.MASTER_TOOLS)
            _, args = await call('open', engine=tool, **other)
            assert args[args.index('-s')+1] == tool
            if tool == 'claude':
                assert 'active-project-claude.json' in args[args.index('--append-system-prompt')+1]
            sockets.add(args[args.index('-S')+1])
            assert agent.target_file(tool).stat().st_mode & 0o777 == 0o600
            assert target.read_bytes() == previous
            _, resumed = await call('resume', 'start', engine=tool, **other)
            assert resumed[resumed.index('-S')+1] == args[args.index('-S')+1]
        assert len(sockets) == 4
        assert not (await call('open',engine='shell', **other))[1]
        registration.chmod(0o644)
        assert 'master' not in (await call('status'))[0]


async def main(tmp):
    await check_rgb.verify(tmp, '/usr/bin/tmux')
    path = tmp / 'workspace' / 'repo'
    path.mkdir(parents=True)
    (path / '.git').mkdir()
    await check_stations(tmp, path)
    check_mac_network()
    check_master_launch()
    await check_master(tmp, path)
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
    assert 'shell' in s.available()
    probe = subprocess.run(s.runner(home, 'shell'), input='pwd; exit\n', text=True, capture_output=True,
                           cwd=path, timeout=8)
    assert probe.returncode == 0 and str(path) in probe.stdout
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
