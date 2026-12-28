"""Bounded WebSocket bridge for the native Gunicorn admin on its configured host."""
import contextlib
import http.client
import os
from pathlib import Path
import selectors
import socket
import threading

from flask import Response, abort, request, send_file

ROOT = Path.home() / '.local/share/xdocker-terminal/node_modules/@xterm'
SOCKET = Path('/run/user') / str(os.getuid()) / 'xdocker-terminal/console.sock'
ASSETS = {'xterm.js': 'xterm/lib/xterm.js', 'xterm.css': 'xterm/css/xterm.css',
          'fit.js': 'addon-fit/lib/addon-fit.js'}


def connect():
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        upstream.settimeout(8)
        upstream.connect(str(SOCKET))
        return upstream
    except OSError:
        upstream.close()
        raise


def bridge(client, upstream):
    # Both clients are blocking sockets. Bound stalled writes and idle sessions.
    # aiohttp sends heartbeats every 20s and owns framing, close and authorization.
    client.settimeout(10)
    upstream.settimeout(10)
    with selectors.DefaultSelector() as selector:
        selector.register(client, selectors.EVENT_READ, upstream)
        selector.register(upstream, selectors.EVENT_READ, client)
        while True:
            ready = selector.select(75)
            if not ready:
                return
            for key, _ in ready:
                buf = key.fileobj.recv(32768)
                if not buf:
                    return
                key.data.sendall(buf)


class Upgrade(Response):
    """Gunicorn handles the 101 response headers. No WebSocket frames use WSGI bodies."""
    def __init__(self, slots, session):
        super().__init__(status=101)
        self.slots = slots
        self.session = session

    def __call__(self, environ, start_response):
        client = environ['gunicorn.socket']
        if not self.slots.acquire(blocking=False):
            return Response(status=503)(environ, start_response)
        try:
            try:
                upstream = connect()
            except OSError:
                return Response(status=503)(environ, start_response)
            with upstream:
                try:
                    # Reconstruct only the fixed upgrade, never proxy arbitrary URLs or headers.
                    conn = http.client.HTTPConnection(environ['HTTP_HOST'])
                    conn.sock = upstream
                    conn.request('GET', '/terminal/socket', headers={
                        'Host': environ['HTTP_HOST'], 'Origin': environ['HTTP_ORIGIN'],
                        'Cookie': 'xdocker_session=' + self.session, 'Upgrade': 'websocket', 'Connection': 'Upgrade',
                        'Sec-WebSocket-Key': environ['HTTP_SEC_WEBSOCKET_KEY'],
                        'Sec-WebSocket-Version': '13',
                    })
                    with conn.getresponse() as response:
                        accept = response.getheader('Sec-WebSocket-Accept')
                        if response.status != 101 or not accept:
                            return Response(status=403)(environ, start_response)
                except (OSError, ValueError, http.client.HTTPException):
                    return Response(status=503)(environ, start_response)
                headers = [('Connection','Upgrade'), ('Upgrade','websocket'), ('Sec-WebSocket-Accept',accept)]
                try:
                    start_response('101 Switching Protocols', headers)(b'')
                    bridge(client, upstream)
                except OSError:
                    pass
                finally:
                    # Never re-use an upgraded connection for another HTTP request.
                    with contextlib.suppress(OSError):
                        client.shutdown(socket.SHUT_RDWR)
                return []
        finally:
            self.slots.release()


def register_terminal(app, domain):
    if not domain or not app.config.get('NATIVE_MODE') or not app.config.get('NATIVE_OPERATIONS_ENABLED'):
        return
    # Reserve half the four native threads for ordinary admin calls and session revalidation.
    slots = threading.BoundedSemaphore(2)
    app.extensions['terminal_available'] = lambda: request.host == domain and SOCKET.is_socket()

    @app.get('/api/terminal/<asset>')
    def terminal_asset(asset):
        if request.host != domain or asset not in ASSETS:
            abort(404)
        path = ROOT / ASSETS[asset]
        if not path.is_file() or path.resolve() != path:
            abort(404)
        return send_file(path, conditional=False)

    @app.get('/api/terminal/socket', websocket=True)
    def terminal_socket():
        # The regular /api/ before_request has already checked the admin cookie.
        scheme = request.environ['wsgi.url_scheme']
        if (request.host != domain or scheme not in ('http','https')
                or request.headers.get('Origin') != scheme + '://' + domain
                or request.headers.get('Sec-WebSocket-Version') != '13'
                or not request.headers.get('Sec-WebSocket-Key')
                or request.query_string or request.content_length or request.headers.get('Transfer-Encoding')):
            abort(403)
        if not request.environ.get('gunicorn.socket'):
            abort(503)
        return Upgrade(slots, request.cookies['xdocker_session'])
