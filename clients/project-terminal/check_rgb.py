"""Isolated color transport check. No user CLI, credentials or existing socket."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import station_agent as agent


class Capture:
    def __init__(self):
        self.data = bytearray()
        self.ready = asyncio.Event()

    async def send_json(self, msg):
        assert msg['state'] == 'connected'

    async def send_bytes(self, chunk):
        self.data.extend(chunk)
        if b'fixture-done' in self.data:
            self.ready.set()

    async def __aiter__(self):
        await self.ready.wait()
        if False:
            yield None


async def verify(tmp, binary):
    assert binary
    colors = ['255;222;151', '255;117;151', '136;239;139']
    program = tmp / 'rgb-fixture'
    program.write_text('#!/bin/sh\n' +
                       'echo "早先的回答"; i=0; while [ "$i" -lt 40 ]; do echo "history-$i"; i=$((i+1)); done\n' +
                       'printf "%s %s\\n" "$TERM" "$COLORTERM"\n' +
                       ''.join(f'printf "\\033[38;2;{rgb}mtext\\033[0m "\n' for rgb in colors) +
                       'printf "fixture-done\\n"\nexec sleep 30\n')
    program.chmod(0o700)
    prefix = 'xd-rgb-' + str(os.getpid())
    legacy = ('start', '123.' + prefix + '-codex')
    env = dict(HOME=str(tmp), USER=os.environ.get('USER', 'tester'), PATH=agent.SEARCH,
               TERM='xterm-256color', COLORTERM='truecolor', SHELL='/bin/sh', LANG='en_US.UTF-8')

    async def capture(args, rows=24):
        sock = Capture()
        cmd = [sys.executable, '-IB', str(agent.HERE / 'station_agent.py'), '--pty', *args]
        await asyncio.wait_for(agent.run_pty(sock, tmp, dict(cols=96, rows=rows), cmd, env), 8)
        assert b'fixture-done' in sock.data, bytes(sock.data[:300])
        return bytes(sock.data).replace(b':', b';')

    with patch.object(agent, 'ROOT', tmp), patch.object(agent, 'tmux_binary', return_value=binary), \
            patch.object(agent, 'screen_state', return_value=legacy):
        cmd = agent.tmux_command(binary, prefix)
        try:
            assert agent.session_state(prefix, 'codex') == ('interactive', legacy[1], binary)
            for action in ('open', 'resume'):
                data = await capture(agent.client_command(prefix, 'codex', str(program), action, legacy[1], binary))
                assert b'tmux-256color' in data and b'truecolor' in data, data[:350]
                for rgb in colors:
                    assert rgb.encode() in data, data[:350]
                for _ in range(30):
                    if agent.session_state(prefix, 'codex')[0] != 'busy':
                        break
                    await asyncio.sleep(0.05)
                assert agent.session_state(prefix, 'codex') == ('start', legacy[1], binary)
                assert agent.session_state(prefix, 'shell')[0] == 'occupied'
                saved = agent.retained_lines(prefix, binary)
                assert '早先的回答\nhistory-0\nhistory-1\n' in saved and 'fixture-done' not in saved
                print('RGB heading, emphasis and path OK:', action)
        finally:
            subprocess.run([*cmd, 'kill-server'], env=env, capture_output=True, timeout=5)
    if sys.platform == 'darwin':
        try:
            old = await capture([agent.SCREEN, '-c', '/dev/null', '-S', prefix, str(program)])
            print('System Screen preserved RGB samples:', sum(c.encode() in old for c in colors))
            # Resolve the detached session exactly as the station does.
            for _ in range(30):
                listing = subprocess.run([agent.SCREEN, '-ls', prefix], capture_output=True, text=True)
                matches = [line.split()[0] for line in listing.stdout.splitlines()
                           if '.' + prefix + '\t' in line and '(Detached)' in line]
                if matches:
                    break
                await asyncio.sleep(.05)
            assert len(matches) == 1
            # macOS Screen marks itself detached while the previous PTY is
            # still closing. Allow the normal reattachment interval.
            await asyncio.sleep(2.5)
            saved = await capture([agent.SCREEN, '-r', matches[0]], rows=124)
            assert '早先的回答'.encode() in saved and b'history-0' in saved
            print('Screen restored Chinese history in the expanded grid')
        finally:
            subprocess.run([agent.SCREEN, '-S', prefix, '-X', 'quit'], env=env, capture_output=True, timeout=5)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='xd-rgb-', dir='/tmp') as tmp:
        asyncio.run(verify(Path(tmp), agent.tmux_binary()))
