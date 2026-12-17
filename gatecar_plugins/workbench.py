"""Full native workbench hosted as an optional application service.

The retained pages consume the selected public session/scheduler. They do not
create a second simulator or kernel. The host owns its listener and telemetry;
recording storage, update service and V1 extensions remain injected services.
"""
import base64
from copy import deepcopy
import json
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from .runtime import PluginRuntime
from .plugin_progress import Transfers
from .scenario_plugins import PluginLibrary,TRACK_FORMAT,FORMATS
from .plugin_market import MarketSettings
from .transport import _LoopbackHTTPServer,write_chunks


class SessionVehicle:
    def __init__(self,commands,session,scheduler):
        self.commands=commands
        self.session=session
        self.scheduler=scheduler
        self.pause=lambda:None

    def read(self,callback):
        operation=getattr(self.session,'compatibility_read',None)
        if not callable(operation):raise RuntimeError('Selected session does not expose native workbench capabilities')
        def invoke(engine):
            sim=getattr(engine,'sim',None)
            if sim is None:raise RuntimeError('Selected engine does not expose native workbench capabilities')
            return callback(sim)
        return operation(invoke)

    def mutate(self,callback):
        self.pause()
        return self.session.compatibility_call(lambda engine:callback(engine.sim))

    def snapshot(self):return self.session.snapshot()['engine']

    @property
    def track(self):return SimpleNamespace(payload=self.session.describe_scene)

    def engine_service(self,model):
        for row in self.commands.catalog()['engines']:
            if row.get('capabilities',{}).get('engine')==model:return row['service']
        raise ValueError('Vehicle engine is not available: '+str(model))

    def reset(self,updates=None):
        self.pause()
        updates=dict(updates or {})
        model=updates.pop('drive_model',None)
        if model is not None and model!=self.drive_model:
            updates.update(python_source=None,workspace_files=None,controller_import=None,mode='demo')
            self.commands.execute('configure',dict(engine=self.engine_service(model),config=updates,
                services={k:v for k,v in self.session.selection.items() if k!='controller'}))
        else:self.session.reconfigure(config=updates)
        return self.snapshot()

    def step(self,ticks=10):
        self.pause()
        self.scheduler.run(max(1,min(400,int(ticks))))
        return self.snapshot()

    def stop(self):
        return self.mutate(lambda sim:sim.stop())

    def run_workspace(self,files,updates):
        self.pause()
        config={**updates,'workspace_files':files,'python_source':None,'controller_import':None,'mode':'user_code'}
        model=config.pop('drive_model',None)
        if model is not None and model!=self.drive_model:
            self.commands.execute('configure',dict(engine=self.engine_service(model),config=config,
                services={k:v for k,v in self.session.selection.items() if k!='controller'}))
        else:self.session.reconfigure(config=config,clear_controller=True)
        diagnostics=self.session.compatibility_read(lambda engine:getattr(engine,'controller_diagnostics',''))
        return dict(state=self.snapshot(),diagnostics=diagnostics or '编译成功，控制器已载入。')

    def import_python(self,filename,source):
        self.pause()
        self.session.reconfigure(config=dict(controller_import=dict(filename=filename,base64=base64.b64encode(source).decode('ascii')),
            python_source=None,workspace_files=None,mode='user_code'),clear_controller=True)
        return self.snapshot()

    def prepare_collision_test(self,scenario,speed):
        return self.mutate(lambda sim:sim.prepare_collision_test(scenario,speed))

    def csv(self):return self.read(lambda sim:sim.csv())

    def load_plugin(self,item):
        from integrations.plugin_courses import scene_data
        self.pause()
        selection={key:value for key,value in self.session.selection.items() if key!='scene'}
        self.session.reconfigure(scene=dict(data=scene_data(item),id=item['id']),selection=selection,
            config=dict(mode='demo'))
        return self.snapshot()

    def clear_plugin(self):
        self.pause()
        selection={key:value for key,value in self.session.selection.items() if key!='scene'}
        self.session.reconfigure(scene={},selection=selection,
            config=dict(mode='demo'))
        return self.snapshot()

    def __getattr__(self,name):
        value=self.read(lambda sim:getattr(sim,name))
        if callable(value):return lambda *args,**kwargs:self.mutate(lambda sim:getattr(sim,name)(*args,**kwargs))
        return deepcopy(value)


class PluginView:
    def __init__(self,vehicle):object.__setattr__(self,'vehicle',vehicle)
    def snapshot(self):
        from .engines.legacy_app import PluginView as NativeView
        return self.vehicle.read(lambda sim:NativeView(sim).snapshot())
    def __getattr__(self,name):
        from .engines.legacy_app import PluginView as NativeView
        value=self.vehicle.read(lambda sim:getattr(NativeView(sim),name))
        if callable(value):return lambda *args,**kwargs:self.vehicle.mutate(lambda sim:getattr(NativeView(sim),name)(*args,**kwargs))
        return deepcopy(value)
    def __setattr__(self,name,value):
        from .engines.legacy_app import PluginView as NativeView
        self.vehicle.mutate(lambda sim:setattr(NativeView(sim),name,value))


class ManagerView:
    def __init__(self,sim,name):self.sim,self.name=sim,name
    def describe(self):return self.sim.read(lambda sim:getattr(sim.runtime,self.name).describe())
    def list(self):return self.sim.read(lambda sim:getattr(sim.runtime,self.name).list())
    def metadata(self):return self.sim.read(lambda sim:getattr(sim.runtime,self.name).metadata())
    def configure(self,sim,chain):
        self.sim.pause()
        self.sim.session.reconfigure(selection={**self.sim.session.selection,'processors':chain})
        return self.describe()
    def select(self,sim,service,parameters=None):
        self.sim.pause()
        key='scene' if self.name=='scenes' else 'controller'
        value=service if key=='scene' else dict(service=service,parameters=parameters or {})
        self.sim.session.reconfigure(selection={**self.sim.session.selection,key:value})
        return self.list() if key=='scene' else self.describe()
    def forget(self,sim=None,stop=False):
        self.sim.pause()
        key='scene' if self.name=='scenes' else 'controller'
        self.sim.session.reconfigure(selection={k:v for k,v in self.sim.session.selection.items() if k!=key},
            config=dict(mode='demo') if stop else None)


class BorrowedHost:
    def __init__(self,legacy,sim,v2):self.legacy,self.sim,self.v2=legacy,sim,v2
    def provides(self):return self.legacy.provides()
    def list(self):return sorted(self.legacy.list()+self.v2.list(),key=lambda row:row['id'])
    def guard_id(self,identifier):return self.v2.guard_id(identifier)
    def _legacy_action(self,name,*args,**kwargs):
        self.sim.pause()
        def change():
            with self.legacy._lock:
                if self.legacy.host is None:raise RuntimeError('Native workbench engine is unavailable')
                before={key:id(value) for key,value in self.legacy.host.provides().items() if key.startswith('filter:')}
                result=getattr(self.legacy.host,name)(*args,**kwargs)
                changed=before!={key:id(value) for key,value in self.legacy.host.provides().items() if key.startswith('filter:')}
            if changed:self.sim.session.reconfigure()
            return result
        return self.sim.session.maintenance(change)
    def rescan(self):
        self._legacy_action('rescan')
        self.v2.rescan()
        return self.list()
    def enable_all(self):
        return {**self._legacy_action('enable_all'),**self.v2.enable_all()}
    def disable_all(self):
        return {**self._legacy_action('disable_all'),**self.v2.disable_all()}
    def __getattr__(self,name):
        if name in ('logs','errors','_entries','dir'):
            with self.legacy._lock:
                return getattr(self.legacy.host,name,[] if name in ('logs','errors') else {})
        if name in ('enable','disable','reload'):
            def operation(*args,**kwargs):
                self.sim.pause()
                identifier=args[0]
                self.v2.guard_id(identifier)
                if identifier in self.v2.records or identifier in self.v2.invalid:
                    return getattr(self.v2,name)(*args,**kwargs)
                return self._legacy_action(name,*args,**kwargs)
            return operation
        with self.legacy._lock:
            if self.legacy.host is None:raise RuntimeError('Native workbench engine is unavailable')
            return getattr(self.legacy.host,name)


class KernelDiagnostics:
    """Do not block disposal on a request waiting for the kernel mutation lock."""
    def __init__(self,kernel):
        self.kernel=kernel
        self.cached=kernel.describe()
    def describe(self):
        if self.kernel._lock.acquire(blocking=False):
            try:self.cached=self.kernel.describe()
            finally:self.kernel._lock.release()
        return deepcopy(self.cached)


class WorkbenchRuntime(PluginRuntime):
    def __init__(self,sim,legacy,updater,kernel,distribution):
        # Borrow the existing V1 host and application kernel. In particular,
        # do not invoke PluginRuntime.__init__(), which owns a legacy kernel.
        self.sim,self.data_root=sim,legacy.root.parent
        resources=getattr(distribution,'workbench_resources',None)
        resources=resources() if callable(resources) else None
        if resources and resources['library'].plugin_root.resolve()!=legacy.root.resolve():
            raise ValueError('Full workbench requires legacy.host.root and distribution.local.root to match')
        self.market_supported=bool(resources)
        self.lock=resources['lock'] if resources else threading.RLock()
        self.plugins=resources['library'] if resources else PluginLibrary(self.data_root/'plugins-v1.json',legacy.root)
        self.market=resources['settings'] if resources else MarketSettings(self.data_root/'market-v1.json')
        from .workbench_plugins import InstalledV2
        self.installed_v2=InstalledV2(kernel,legacy,resources.get('installed_state',{}) if resources else {})
        self.plugin_host=BorrowedHost(legacy,sim,self.installed_v2)
        self.kernel=KernelDiagnostics(kernel)
        self.updater=updater
        self.formats={TRACK_FORMAT:dict(FORMATS[TRACK_FORMAT])}
        self._plugin_formats={}
        self.transfers=Transfers()
        self.assistant_reviews={};self.cleanup_pending={}
        self.install_slots=threading.BoundedSemaphore(2)
        self.closed=False
        self.adapter=SimpleNamespace(native=lambda handler:sim,view=PluginView,load=lambda value,item:value.load_plugin(item),restore=lambda value:value.clear_plugin())
        self.scenes=ManagerView(sim,'scenes');self.sensors=ManagerView(sim,'sensors');self.controllers=ManagerView(sim,'controllers')
        self._sync_plugin_formats()
    def handle(self,handler,method):
        path=urlsplit(handler.path).path
        if self.updater is None and path.startswith('/api/plugin-updates'):
            handler.json(dict(error='当前组合未配置应用更新服务'),501)
            return True
        if not self.market_supported and path.startswith(('/api/plugin-market/','/api/plugin-assistant/','/api/plugins/v1/')):
            handler.json(dict(error='当前分发服务未提供完整市场协议，请使用服务面板或提供者的市场界面。'),501)
            return True
        return super().handle(handler,method)
    def close(self):
        self.installed_v2.close()
        with self.lock:
            self.closed=True
            for entry in self.assistant_reviews.values():self.release_review(entry)
            self.assistant_reviews.clear()
            for package in list(self.cleanup_pending.values()):self.release_review((0,package,None))
            if self.cleanup_pending:raise RuntimeError('Workbench package cleanup incomplete')


class Workbench:
    features=['vehicles','simulation','collision','calibration','python-import','workspace',
              'hardware','recording','replay-frames','plugin-market','plugin-management','csv']

    def __init__(self,commands,legacy,replays,transport,scope,session,scheduler,updater,distribution,*,port=0,running_poll_ms=200):
        if type(running_poll_ms) is not int or not 16 <= running_poll_ms <= 200:
            raise ValueError('running_poll_ms must be an integer between 16 and 200')
        if any(not callable(getattr(session,name,None)) for name in ('compatibility_read','compatibility_call','maintenance')):
            raise ValueError('application.workbench requires a session with native compatibility capabilities; select a compatible UI/composition')
        if not session.compatibility_read(lambda engine:getattr(engine,'sim',None) is not None):
            raise ValueError('application.workbench requires a native workbench engine; select a compatible UI/composition')
        if any(not hasattr(legacy,name) for name in ('_lock','host','root')):
            raise ValueError('application.workbench requires the native legacy host compatibility capabilities')
        root=Path(__file__).resolve().parents[1]
        native=str(root/'threewheel')
        if native not in sys.path:sys.path.insert(0,native)
        from threewheel.server import Handler as RetainedHandler,ROOT
        from hardware_link import Telemetry
        self.session,self.scheduler=session,scheduler
        self._live_snapshot = getattr(session,'latest_engine_snapshot',None) if running_poll_ms < 200 else None
        self.parent_origin=transport.endpoint
        self.closed=False
        self._disposed=False
        self._lock=threading.RLock();self._request_lock=threading.Lock()
        self._requests={};self._runner=None;self.error='';self.pause_reason='';self._client_seen=time.monotonic()
        self.sim=SessionVehicle(commands,session,scheduler);self.sim.pause=self.pause
        self.plugins=WorkbenchRuntime(self.sim,legacy,updater,scope.kernel,distribution)
        self.hardware=Telemetry(store=replays)
        self.replays=replays
        owner=self
        class Handler(RetainedHandler):
            def setup(self):
                super().setup();self.connection.settimeout(3)
                with owner._request_lock:owner._requests[threading.current_thread()]=self.connection
            def finish(self):
                try:super().finish()
                finally:
                    with owner._request_lock:owner._requests.pop(threading.current_thread(),None)
            def handle(self):
                try:super().handle()
                except (ConnectionError,TimeoutError,OSError):pass
            def allowed(self):
                origin=self.headers.get('Origin')
                origins=(f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}')
                if not self.is_local() or self.headers.get('Sec-Fetch-Site')=='cross-site' or origin and origin not in origins:
                    self.json(dict(error='Local same-origin requests required'),403);return False
                if owner.closed:self.json(dict(error='Workbench closed'),503);return False
                return True
            def send(self,body,mime='application/json; charset=utf-8',status=200):
                if isinstance(body,str):body=body.encode('utf-8')
                self.send_response(status);self.send_header('Content-Type',mime)
                if mime.startswith('text/csv'):
                    filename='hardware.csv' if urlsplit(self.path).path.startswith('/api/hardware/') else 'simulation.csv'
                    self.send_header('Content-Disposition','attachment; filename="'+filename+'"')
                self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers()
                view=memoryview(body)
                write_chunks(self,(view[offset:offset+65536] for offset in range(0,len(view),65536)))
            def do_GET(self):
                if not self.allowed():return
                path=urlsplit(self.path).path
                pages={'/':'index.html','/index.html':'index.html','/hardware.html':'hardware.html','/replay.html':'replay.html'}
                if path in pages or path=='/plugins/marketplace.html':
                    source=ROOT/pages[path] if path in pages else root/'gatecar_plugins/web/marketplace.html'
                    html=source.read_text(encoding='utf-8')
                    html=html.replace('<body>', '<body data-plugin-host-origin='+json.dumps(owner.parent_origin)
                                      +f' data-running-poll-ms="{running_poll_ms}">')
                    bridge=(root/'gatecar_plugins/web/workbench-bridge.js').read_text(encoding='utf-8')
                    html=html.replace('</body>','<script>'+bridge+'</script></body>')
                    html=html.replace('</head>','<style>body>header{display:none!important}body{background:#eef2f5}</style></head>')
                    return self.send(html,'text/html; charset=utf-8')
                if path=='/api/state':
                    owner._client_seen=time.monotonic()
                    return self.json(owner.state())
                if path=='/api/heartbeat':
                    owner._client_seen=time.monotonic()
                    return self.json(dict(ok=True))
                return super().do_GET()
            def do_POST(self):
                if not self.allowed():return
                path=urlsplit(self.path).path
                if path in ('/api/run','/api/pause'):
                    try:
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<=size<=1024:raise ValueError('Invalid run command')
                        if json.loads(self.rfile.read(size) or b'{}')!={}:raise ValueError('Run command accepts no arguments')
                        if path=='/api/run':owner.run()
                        else:owner.pause()
                        return self.json(owner.state())
                    except (ValueError,RuntimeError) as error:return self.json(dict(error=str(error)),409)
                if path.startswith(('/api/plugin-','/api/plugins/')):
                    try:owner.pause()
                    except RuntimeError as error:return self.json(dict(error=str(error)),409)
                return super().do_POST()
        class Server(_LoopbackHTTPServer):
            def service_actions(self):
                if owner._lock.acquire(blocking=False):
                    try:
                        if owner._runner is not None and owner._runner.is_alive() and time.monotonic()-owner._client_seen>5:
                            owner.pause_reason='client-disconnected'
                            owner.session.pause()
                    finally:owner._lock.release()
                if owner.plugins.lock.acquire(blocking=False):
                    try:owner.plugins.expire()
                    finally:owner.plugins.lock.release()
        try:self.server=Server(('127.0.0.1',port),Handler)
        except BaseException:
            self.hardware.close();self.plugins.close();raise
        self.server.daemon_threads=True
        self.server.sim=self.sim;self.server.hardware=self.hardware;self.server.replays=self.replays
        self.server.plugins=self.plugins;self.server.lock=threading.RLock()
        self.thread=threading.Thread(target=self.server.serve_forever,name='gatecar-workbench')
        try:self.thread.start()
        except BaseException:
            self.server.server_close();self.hardware.close();self.plugins.close();raise
        self.endpoint='http://127.0.0.1:'+str(self.server.server_port)

    def state(self):
        state=self._live_snapshot() if callable(self._live_snapshot) else self.sim.snapshot()
        return {**state,'session_state':self.session.state,'workbench_running':self.session.state=='running' or bool(self._runner and self._runner.is_alive()),
                'workbench_error':self.error,'workbench_pause_reason':self.pause_reason}

    def run(self):
        with self._lock:
            if self.closed:raise RuntimeError('Workbench closed')
            self._client_seen=time.monotonic()
            if self._runner is not None and self._runner.is_alive():
                if self.session.state=='running':return
                self.pause(reason='restart')
            self.error=''
            self.pause_reason=''
            def drive():
                try:self.scheduler.run(1_000_000)
                except Exception as error:self.error=str(error)
            self._runner=threading.Thread(target=drive,name='gatecar-workbench-driver')
            self._runner.start()

    def pause(self,reason='requested'):
        with self._lock:
            self.pause_reason=reason
            self.session.pause()
            runner=self._runner
            if runner is not None and runner is not threading.current_thread():
                deadline=time.monotonic()+5
                while runner.is_alive() and time.monotonic()<deadline:
                    # A just-started scheduler may still be preparing its run.
                    # Keep the pause request in force until its driver exits.
                    self.session.pause()
                    runner.join(timeout=.02)
                if runner.is_alive():raise RuntimeError('Workbench driver has not stopped')
            wait=getattr(self.scheduler,'wait_idle',None)
            if callable(wait):wait()

    def close(self):
        with self._lock:
            if getattr(self,'_disposed',False):return
            self.closed=True
        self.pause(reason='closed')
        self.session.compatibility_call(lambda engine:engine.stop())
        self.server.shutdown();self.thread.join();self.server.server_close()
        with self._request_lock:pending=list(self._requests.items())
        for thread,connection in pending:
            try:connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        for thread,connection in pending:
            if thread is not threading.current_thread():thread.join(timeout=5)
        errors=[]
        for resource in (self.hardware,self.plugins):
            try:resource.close()
            except Exception as error:errors.append(str(error))
        if any(thread.is_alive() for thread,connection in pending):errors.append('Workbench requests remain active')
        if errors:raise RuntimeError('; '.join(errors))
        self._disposed=True
