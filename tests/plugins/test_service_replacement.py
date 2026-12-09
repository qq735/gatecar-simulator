"""Replacement and concurrent shutdown acceptance through public service APIs."""
import http.client
import hashlib
import json
import socket
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlsplit

import pytest

from gatecar_plugins.assembly import Application

ROOT = Path(__file__).resolve().parents[2]


PUBLIC_SESSION = '''from gatecar_plugins.session import Session
class PublicSession:
    __slots__ = ('delegate',)
    allowed = frozenset(('dt_s','state','definition','selection','config','scene',
        'reset','run','pause','step','advance','prepare_run','snapshot','claim_driver',
        'finish_driver','reconfigure','recording_snapshot','describe_scene',
        'execution_diagnostics','close'))
    def __init__(self, definition):
        self.delegate = Session(definition)
        self.delegate.reset(scene={'boundary_m':1000})
    def __getattr__(self,name):
        if name not in self.allowed:
            raise AttributeError(name)
        return getattr(self.delegate,name)
    def snapshot(self):
        return dict(self.delegate.snapshot(),implementation=LABEL)
def setup(ctx):
    value=PublicSession(ctx.require('engine.minimal'))
    ctx.cleanup(value.close)
    ctx.provide('simulation.session',value)
'''


def replacement_config(tmp_path, provider='public-session-a'):
    paths = [str(ROOT/'examples/plugins/engine-minimal')]
    for suffix in ('a','b'):
        identifier = 'public-session-'+suffix
        package = tmp_path/identifier
        package.mkdir(exist_ok=True)
        manifest = dict(schema='gatecar.plugin.v2',id=identifier,name=identifier,version='1.0.0',entry='entry.py',
                        provides=[dict(name='simulation.session',version='1.0.0')],
                        inject=[dict(name='engine.minimal',version='>=1.0.0')])
        (package/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
        (package/'entry.py').write_text('LABEL='+repr(suffix)+'\n'+PUBLIC_SESSION,encoding='utf-8')
        paths.append(str(package))
    return dict(schema='gatecar.application.v1',plugins=paths,engine='engine.minimal',
                providers={'simulation.session':provider,'simulation.scheduler':'scheduler.realtime'},
                builtins=['storage.memory','application.telemetry','application.commands','transport.http','scheduler.realtime'],
                run={'ticks':4,'command':{'speed_m_s':.1}})


def request(endpoint, path, body=None):
    url = urlsplit(endpoint)
    connection = http.client.HTTPConnection(url.hostname,url.port,timeout=5)
    try:
        connection.request('GET' if body is None else 'POST',path,
                           body=None if body is None else json.dumps(body),headers={'Content-Type':'application/json'})
        response = connection.getresponse()
        return response.status,json.loads(response.read())
    finally:
        connection.close()


def test_native_workbench_rejects_session_without_compatibility_capability(tmp_path):
    config=replacement_config(tmp_path)
    config['builtins'] += ['legacy.host','storage.replays','application.workbench']
    config['parameters']={'legacy.host':{'root':str(tmp_path/'installed')},'storage.replays':{'root':str(tmp_path/'replays')}}
    with pytest.raises(Exception,match='native compatibility capabilities'):
        Application(config,tmp_path)


@pytest.mark.parametrize('provider,label',[('public-session-a','a'),('public-session-b','b')])
def test_replacement_session_with_public_contract_runs_official_commands_and_http(tmp_path,provider,label):
    with Application(replacement_config(tmp_path,provider),tmp_path) as app:
        session = app.kernel.root.get('simulation.session')
        assert not any(hasattr(session,name) for name in ('_lock','_engine','_driver','scope','execution'))
        host = app.kernel.root.get('transport.http')
        assert request(host.endpoint,'/api/state')[1]['implementation'] == label
        status,result = request(host.endpoint,'/api/commands/run',{'ticks':4,'command':{'speed_m_s':.1}})
        assert status == 200 and result['tick'] == 4
        assert request(host.endpoint,'/api/diagnostics')[0] == 200
        assert request(host.endpoint,'/api/catalog')[1]['engine'] == 'engine.minimal'
        assert request(host.endpoint,'/api/commands/save',{'key':'replacement-check'})[0] == 200
        assert app.kernel.root.get('storage.documents').get('replacement-check')['implementation'] == label


def test_large_http_asset_completes_for_progressing_slow_reader(tmp_path,monkeypatch):
    payload = b'asset-block-' * (2*1024*1024//12)
    with Application(replacement_config(tmp_path), tmp_path) as app:
        host = app.kernel.root.get('transport.http')
        handler_type = host.server.RequestHandlerClass
        original_setup = handler_type.setup
        def setup(handler):
            original_setup(handler)
            handler.connection.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,16384)
        monkeypatch.setattr(handler_type,'setup',setup)
        host.routes.register('GET', '/slow-asset', lambda _: ('application/octet-stream',payload))
        url = urlsplit(host.endpoint)
        connection = http.client.HTTPConnection(url.hostname,url.port,timeout=5)
        try:
            connection.sock = socket.socket()
            connection.sock.settimeout(5)
            connection.sock.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,65536)
            connection.sock.connect((url.hostname,url.port))
            connection.request('GET','/slow-asset')
            response = connection.getresponse()
            assert response.status == 200
            received = bytearray()
            deadline = time.monotonic()+20
            while chunk := response.read(16384):
                assert time.monotonic()<deadline,'slow-reader acceptance exceeded its total deadline'
                received.extend(chunk)
                time.sleep(.04)
            assert len(received) == len(payload)
            assert hashlib.sha256(received).digest() == hashlib.sha256(payload).digest()
        finally:
            connection.close()


WORKER = '''import concurrent.futures,faulthandler,http.client,json,os,socket,sys,threading,time
from pathlib import Path
faulthandler.dump_traceback_later(12)
sys.path.insert(0,ROOT)
from gatecar_plugins.assembly import Application
def request(endpoint,path,body=None):
    from urllib.parse import urlsplit
    url=urlsplit(endpoint)
    conn=http.client.HTTPConnection(url.hostname,url.port,timeout=5)
    try:
        conn.request('GET' if body is None else 'POST',path,body=None if body is None else json.dumps(body),headers={'Content-Type':'application/json'})
        response=conn.getresponse()
        return response.status,json.loads(response.read())
    finally:conn.close()
before=set(threading.enumerate())
app=Application(json.loads(Path(sys.argv[1]).read_text()),Path(sys.argv[1]).parent)
host=app.kernel.root.get('transport.http')
port=host.server.server_port
pool=concurrent.futures.ThreadPoolExecutor(max_workers=1)
idle=None
try:
    future=pool.submit(request,host.endpoint,'/api/commands/run',{'ticks':2000,'command':{'speed_m_s':.01}})
    deadline=time.monotonic()+3
    while True:
        state=request(host.endpoint,'/api/state')[1]
        if state['state']=='running' and state['tick']>=2:break
        assert time.monotonic()<deadline,'paced run did not begin'
        time.sleep(.005)
    if sys.argv[2]=='pause':
        assert request(host.endpoint,'/api/commands/pause',{})[0]==200
        status,result=future.result(timeout=3)
        assert status==200 and 0<result['tick']<2000 and result['state']=='paused',result
        app.close()
    else:
        idle=socket.create_connection(('127.0.0.1',port),timeout=2)
        idle.sendall(('GET /api/state HTTP/1.1\\r\\nHost: localhost:'+str(port)+'\\r\\n').encode())
        started=time.monotonic()
        app.close()
        # Windows may finish a buffered header read only when the configured
        # three-second socket timeout expires, even after shutdown(SHUT_RDWR).
        # Acceptance requires bounded drain and joined threads before return.
        assert time.monotonic()-started<4.5,'close exceeded the bounded request drain'
        try:future.result(timeout=3)
        except (OSError,http.client.HTTPException,json.JSONDecodeError):pass
        try:assert idle.recv(1)==b''
        except OSError:pass
finally:
    if idle is not None:idle.close()
    app.close()
    pool.shutdown(wait=True)
assert not host.thread.is_alive()
assert not host._requests,'HTTP request registry retained completed handlers'
assert not any(t.is_alive() and t not in before for t in threading.enumerate()),'owned request threads leaked'
with socket.socket() as probe:
    # Match HTTPServer's POSIX reuse policy without Windows address sharing.
    if os.name != 'nt':probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    probe.bind(('127.0.0.1',port))
print(json.dumps({'scenario':sys.argv[2],'released':True}))
faulthandler.cancel_dump_traceback_later()
'''


@pytest.mark.parametrize('scenario',['pause','close'])
def test_paced_http_run_can_pause_and_shutdown_drains_requests_in_subprocess(tmp_path,scenario):
    configuration = replacement_config(tmp_path)
    config_path = tmp_path/'app.json'
    config_path.write_text(json.dumps(configuration),encoding='utf-8')
    worker = tmp_path/'acceptance_worker.py'
    worker.write_text('ROOT='+repr(str(ROOT))+'\n'+WORKER,encoding='utf-8')
    try:
        completed = subprocess.run([sys.executable,str(worker),str(config_path),scenario],cwd=ROOT,
                                   capture_output=True,text=True,encoding='utf-8',timeout=15)
    except subprocess.TimeoutExpired as error:
        pytest.fail('HTTP acceptance worker timed out:\n'+(error.stderr or b'').decode('utf-8',errors='replace'))
    assert completed.returncode == 0,completed.stdout+'\n'+completed.stderr
    assert json.loads(completed.stdout.strip()) == {'scenario':scenario,'released':True}


def test_kernel_retains_failed_file_disposer_until_successful_retry(tmp_path):
    import gc
    import weakref
    from gatecar_kernel import Kernel, Plugin
    handles = []
    def setup(ctx):
        resource = (tmp_path/'owned.txt').open('w',encoding='utf-8')
        independent = (tmp_path/'independent.txt').open('w',encoding='utf-8')
        resource.write('resource remains owned across a failed disposer')
        resource.flush()
        handles.extend((weakref.ref(resource),weakref.ref(independent)))
        first = True
        def dispose():
            nonlocal first
            if first:
                first = False
                raise OSError('temporary close failure')
            resource.close()
        ctx.cleanup(independent.close)
        ctx.cleanup(dispose)
    kernel = Kernel()
    try:
        kernel.root.register(Plugin('retry-file',setup))
        kernel.root.enable('retry-file')
        kernel.root.disable('retry-file')
        gc.collect()
        assert handles[0]() is not None and not handles[0]().closed
        assert handles[1]() is None or handles[1]().closed
        assert kernel.describe()['pending_cleanup'] == 1
        assert kernel.retry_cleanup() == 0
        gc.collect()
        assert handles[0]() is None or handles[0]().closed
        assert kernel.describe()['pending_cleanup'] == 0
        assert (tmp_path/'owned.txt').read_text(encoding='utf-8') == 'resource remains owned across a failed disposer'
    finally:
        kernel.close()
