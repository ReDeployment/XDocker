"""In-process admin session and WebSocket upgrade checks. No port or real login."""
from concurrent.futures import ThreadPoolExecutor
import socket
import unittest
from unittest.mock import patch

import test_admin
import native_terminal as terminal


class TerminalTests(unittest.TestCase):
    setUp = test_admin.AdminTests.setUp
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login
    headers = {'Origin':'http://localhost','Connection':'Upgrade','Upgrade':'websocket',
               'Sec-WebSocket-Key':'dGhlIHNhbXBsZSBub25jZQ==','Sec-WebSocket-Version':'13'}
    path = '/api/terminal/socket'

    def enable(self):
        self.app.config.update(NATIVE_MODE=True, NATIVE_OPERATIONS_ENABLED=True)
        terminal.register_terminal(self.app, 'localhost')

    def test_registered_admin_only(self):
        self.enable()
        self.assertEqual(self.client.get(self.path, headers=self.headers).status_code,401)
        self.assertEqual(self.client.get('/api/terminal/xterm.js').status_code,401)
        self.login()
        with patch.object(terminal,'connect') as connect:
            for overrides in ({'Origin':'http://other.test'}, {'Origin':'https://localhost'},
                              {'Origin':''}, {'Sec-WebSocket-Version':'12'}):
                response=self.client.get(self.path,headers=self.headers | overrides)
                self.assertEqual(response.status_code,403)
            self.assertEqual(self.client.get(self.path+'?source=other',headers=self.headers).status_code,403)
            self.assertEqual(self.client.get(self.path,headers=self.headers).status_code,503)
            connect.assert_not_called()
        self.assertEqual(self.client.get('/api/terminal/unknown').status_code,404)
        with patch.object(terminal,'ROOT',self.root):
            path=self.root/'xterm/lib/xterm.js'
            path.parent.mkdir(parents=True)
            path.write_text('fixture')
            with self.client.get('/api/terminal/xterm.js') as res:
                self.assertEqual(res.data,b'fixture')
        with patch.object(terminal,'SOCKET') as sock, self.client.get('/') as res:
            sock.is_socket.assert_called_once()
            self.assertIn("ws://localhost",res.headers['Content-Security-Policy'])

    def test_disabled_by_default(self):
        terminal.register_terminal(self.app,'localhost')
        self.login()
        self.assertEqual(self.client.get('/api/terminal/xterm.js').status_code,404)

    def test_same_login_upgrade_and_duplex(self):
        self.enable()
        self.login()
        def handle(backend,browser):
            msg=b''
            while b'\r\n\r\n' not in msg:
                chunk=backend.recv(4096)
                self.assertTrue(chunk)
                msg+=chunk
            self.assertTrue(msg.startswith(b'GET /terminal/socket HTTP/1.1\r\n'))
            self.assertIn(b'Cookie: xdocker_session=',msg)
            self.assertIn(b'Origin: http://localhost',msg)
            self.assertNotIn(b'X-Other',msg)
            backend.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                            b'Connection: Upgrade\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n')
            browser.sendall(b'input')
            self.assertEqual(backend.recv(50),b'input')
            backend.sendall(b'output')
            self.assertEqual(browser.recv(50),b'output')
            backend.shutdown(socket.SHUT_RDWR)
        browser,client=socket.socketpair()
        backend,upstream=socket.socketpair()
        for sock in (browser,client,backend,upstream):
            self.addCleanup(sock.close)
            sock.settimeout(3)
        with ThreadPoolExecutor(1) as pool, patch.object(terminal,'connect',return_value=upstream):
            future=pool.submit(handle,backend,browser)
            response=self.client.get(self.path,headers=self.headers | {'X-Other':'ignored'},
                                     environ_overrides={'gunicorn.socket':client})
            self.assertEqual(response.status_code,101)
            self.assertEqual(response.headers['Upgrade'],'websocket')
            future.result(timeout=5)
