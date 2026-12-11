"""HTTP host with revocable registrations and owned thread/socket lifetime."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit, parse_qs, quote
from .application_commands import update_status

RESPONSE_STALL_TIMEOUT_S=15


class RouteUnavailable(Exception):
    pass


def write_chunks(handler,chunks):
    """Separate a progressing response's deadline from idle request headers.

    CAD assets exceed 15 MB. A renderer busy decoding another model may pause
    consumption longer than the 3 s header limit without disconnecting.
    """
    previous=handler.connection.gettimeout()
    handler.connection.settimeout(RESPONSE_STALL_TIMEOUT_S)
    try:
        for chunk in chunks:handler.wfile.write(chunk)
    except OSError:
        # Headers were already sent. Appending a JSON error would corrupt this
        # response; close it so the client can detect the incomplete transfer.
        handler.close_connection=True
    finally:
        try:handler.connection.settimeout(previous)
        except OSError:pass  # Lifecycle shutdown may already have closed it.


class _LoopbackHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        # This host binds a numeric loopback address. HTTPServer's reverse DNS
        # lookup can block macOS startup and supplies no information we need.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Routes:
    def __init__(self):
        self._lock = threading.RLock()
        self._handlers = {}
    def register(self, method, path, handler):
        key = method, path
        with self._lock:
            if key in self._handlers: raise ValueError('Route already registered')
            self._handlers[key] = handler
        def revoke():
            with self._lock:
                if self._handlers.get(key) is handler: self._handlers.pop(key)
        return revoke
    def dispatch(self, method, path, body):
        # Resolve atomically, then release the registry lock before user code.
        # An accepted call may finish; revocation prevents new acceptance.
        # Holding this lock during a run would prevent a concurrent pause.
        with self._lock:
            handler = self._handlers.get((method, path))
            if handler is None: raise RouteUnavailable('Route unavailable')
        return handler(body)


class HTTPHost:
    def __init__(self, commands, telemetry, session, *, port=0, ui=None):
        self.routes = Routes()
        self._closed = False
        self._lock = threading.Lock()
        self._request_lock = threading.Lock()
        self._requests = {}
        self.commands = commands
        owner = self
        self._revokers = []
        for command in ('run','pause','step','reset','save','configure','load_controller','replays','project','market','updates'):
            self._revokers.append(self.routes.register('POST', '/api/commands/'+command,
                lambda data, command=command: commands.execute(command, data)))
        self._revokers.append(self.routes.register('GET','/api/state',lambda _:session.snapshot()))
        self._revokers.append(self.routes.register('GET','/api/events',lambda _:telemetry.read()))
        for path, callback in (
            ('/api/catalog',lambda _:commands.catalog()),
            ('/api/replays',lambda _:commands.replays()),
            ('/api/track',lambda _:commands.track()),
            ('/api/market',lambda _:dict(sources=commands.market.sources(),installed=commands.market.installed()) if commands.market else {'sources':[],'installed':[]}),
            ('/api/updates',lambda _:update_status(commands.updater)),
            ('/api/diagnostics',lambda _:session.execution_diagnostics() if callable(getattr(session,'execution_diagnostics',None)) else {'hooks':[],'trace':[]}),
        ):
            self._revokers.append(self.routes.register('GET',path,callback))
        routes = self.routes
        class Handler(BaseHTTPRequestHandler):
            def handle(self):
                try: super().handle()
                except (ConnectionError,TimeoutError,OSError): pass
            def setup(self):
                super().setup()
                self.connection.settimeout(3)
                with owner._request_lock:
                    owner._requests[threading.current_thread()] = self.connection
            def finish(self):
                try: super().finish()
                finally:
                    with owner._request_lock:
                        owner._requests.pop(threading.current_thread(),None)
            def log_message(self, *args): pass
            def do_GET(self): self.handle_request('GET')
            def do_POST(self): self.handle_request('POST')
            def handle_request(self, method):
                port = self.server.server_port
                allowed = (f'127.0.0.1:{port}',f'localhost:{port}')
                if self.headers.get('Host') not in allowed or self.headers.get('Sec-Fetch-Site') == 'cross-site':
                    return self.send_json(403, {'error':'Local same-origin requests required'})
                if self.headers.get('Origin') and self.headers['Origin'] not in tuple('http://'+x for x in allowed):
                    return self.send_json(403, {'error':'Origin rejected'})
                path = urlsplit(self.path).path
                try:
                    size = int(self.headers.get('Content-Length','0'))
                    if not 0 <= size <= 1_000_000: raise ValueError('Request too large')
                    data = json.loads(self.rfile.read(size) or b'{}') if method == 'POST' else {}
                    if not isinstance(data,dict): raise ValueError('Request must be an object')
                    registration = data.pop('_ui',None)
                    if registration is not None:
                        if ui is None or not isinstance(registration,dict): raise RuntimeError('UI registration unavailable')
                        ui.assert_current(registration.get('service'),registration.get('generation'))
                    if path.startswith('/api/plugin-') or path == '/api/commands/legacy':
                        offer = commands.scope.services('legacy.host').get('legacy.host') if commands.scope else None
                        if not offer: raise RouteUnavailable('Legacy host unavailable')
                        legacy = offer['value']
                        query = parse_qs(urlsplit(self.path).query)
                        identifier = query.get('id',[''])[0]
                        if method == 'GET' and path == '/api/plugin-panel':
                            value,csp = legacy.panel(identifier)
                            return self.send_bytes(200,'text/html; charset=utf-8',value,csp=csp)
                        if method == 'GET' and path == '/api/plugin-asset':
                            return self.send_bytes(200,'model/gltf-binary',legacy.asset(identifier))
                        if method == 'GET' and path == '/api/plugin-state':
                            return self.send_json(200,legacy.state(session))
                        if method == 'GET' and path == '/api/plugin-extensions':
                            return self.send_json(200,legacy.inventory())
                        if method == 'POST' and path == '/api/plugin-command':
                            return self.send_json(200,legacy.command(data.get('id'),data.get('args'),session))
                        if method == 'POST' and path == '/api/commands/legacy':
                            action = data.get('action','list')
                            if action not in ('list','enable','disable','reload','rescan'): raise ValueError('Unknown legacy action')
                            maintenance = getattr(session,'maintenance',None)
                            if not callable(maintenance): raise RuntimeError('Session does not support V1 maintenance')
                            value = maintenance(lambda:getattr(legacy,action)(data.get('id')) if action in ('enable','disable','reload') else getattr(legacy,action)())
                            return self.send_json(200,value)
                    if method == 'GET' and path == '/api/updates/file':
                        get_file = getattr(commands.updater, 'file', None)
                        if not callable(get_file): raise RouteUnavailable('更新服务未提供文件下载')
                        # The provider validates the ready attachment; the client cannot select a path.
                        asset = Path(get_file()['path'])
                        with asset.open('rb') as source:
                            self.send_response(200)
                            self.send_header('Content-Type', 'application/octet-stream')
                            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''"+quote(asset.name, safe=''))
                            self.send_header('Content-Length', str(asset.stat().st_size))
                            self.send_header('Cache-Control', 'no-store')
                            self.end_headers()
                            write_chunks(self,iter(lambda:source.read(65536),b''))
                        return
                    if method == 'GET' and path.startswith('/api/ui/assets/') and ui is not None:
                        value,mime = ui.asset(path)
                        return self.send_bytes(200,mime,value)
                    result = routes.dispatch(method, path, data)
                    if isinstance(result, tuple):
                        mime, value = result
                        self.send_bytes(200, mime, value)
                    else: self.send_json(200, result)
                except RouteUnavailable as error: self.send_json(404, {'error':str(error)})
                except FileNotFoundError as error: self.send_json(404, {'error':str(error)})
                except (ValueError, TypeError, RuntimeError) as error: self.send_json(409, {'error':str(error),'code':getattr(error,'code','REQUEST_REJECTED')})
                except (ConnectionError,TimeoutError): pass
                except Exception: self.send_json(500, {'error':'Service failure'})
            def send_json(self, status, data):
                self.send_bytes(status, 'application/json; charset=utf-8', json.dumps(data, allow_nan=False).encode())
            def send_bytes(self, status, mime, value, *, csp=None):
                if isinstance(value, str): value=value.encode('utf-8')
                self.send_response(status); self.send_header('Content-Type', mime)
                self.send_header('Content-Length',str(len(value))); self.send_header('Cache-Control','no-store')
                if csp: self.send_header('Content-Security-Policy',csp)
                self.end_headers()
                # Bound stalled writes without imposing one timeout on an
                # entire GLB download. Each progressing chunk gets its own
                # socket deadline; shutdown still interrupts the connection.
                view = memoryview(value)
                write_chunks(self,(view[offset:offset+65536] for offset in range(0,len(view),65536)))
        self.server = _LoopbackHTTPServer(('127.0.0.1',port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name='gatecar-http')
        try: self.thread.start()
        except BaseException:
            self.server.server_close()
            raise
        self.endpoint = 'http://127.0.0.1:'+str(self.server.server_port)
    def close(self):
        with self._lock:
            if self._closed and not self._requests: return
            self._closed = True
            for revoke in reversed(self._revokers): revoke()
            self.commands.session.pause()
            self.server.shutdown()
            self.thread.join()
            self.server.server_close()
            with self._request_lock: pending = list(self._requests.items())
            import socket
            for thread, connection in pending:
                try: connection.shutdown(socket.SHUT_RDWR)
                except OSError: pass
            for thread, connection in pending:
                if thread is not threading.current_thread(): thread.join(timeout=5)
            if any(thread.is_alive() and thread is not threading.current_thread() for thread, _ in pending):
                raise RuntimeError('HTTP request cleanup incomplete')
