"""Local HTTP service for the three-wheel simulator."""
from pathlib import Path
import argparse,base64,json,mimetypes,re,sys,threading,time,webbrowser
APP_ROOT=Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:sys.path.append(str(APP_ROOT))
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from track import Track
from differential import Simulator
from hardware_link import Telemetry,serial_ports
from replay_store import ReplayStore
from app_paths import BUILD_ROOT

ROOT=Path(__file__).resolve().parent
WORKSPACE_TEMPLATE='/api/controller/workspace/template'
WORKSPACE_RUN='/api/controller/workspace/run'
STATIC_FILES={
    '/':'index.html','/index.html':'index.html','/app.js':'app.js','/style.css':'style.css',
    '/example_controller.py':'example_controller.py','/view3d.js':'view3d.js',
    '/workspace.js':'workspace.js','/vision.js':'vision.js',
    '/vendor/codemirror.js':'vendor/codemirror.js',
    '/vendor/LICENSE_codemirror.txt':'vendor/LICENSE_codemirror.txt',
    '/vendor/three.module.js':'vendor/three.module.js','/vendor/three.core.js':'vendor/three.core.js',
    '/vendor/OrbitControls.js':'vendor/OrbitControls.js','/vendor/GLTFLoader.js':'vendor/GLTFLoader.js',
    '/vendor/BufferGeometryUtils.js':'vendor/BufferGeometryUtils.js',
    '/workspace-api.md':'workspace-api.md',
    '/hardware.html':'hardware.html','/hardware.js':'hardware.js','/hardware.css':'hardware.css',
    '/hardware-setup.md':'hardware-setup.md',
    '/replay.html':'replay.html','/replay.js':'replay.js','/replay.css':'replay.css',
    '/assets/vehicle_threewheel.glb':'assets/vehicle_threewheel.glb',
    '/assets/camera_mount.glb':'assets/camera_mount.glb',
    '/assets/vehicle_legacy.glb':'../web/assets/vehicle.glb',
    '/templates/gatecar_api_v2.h':'sdk/gatecar_api_v2.h',
    '/templates/gatecar_draw.h':'sdk/gatecar_draw.h',
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,body,mime='application/json; charset=utf-8',status=200):
        if isinstance(body,str):body=body.encode('utf-8')
        self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
    def json(self,data,status=200):self.send(json.dumps(data,ensure_ascii=False,allow_nan=False),'application/json; charset=utf-8',status)
    def do_GET(self):
        if getattr(self.server,'plugins',None) and self.server.plugins.handle(self,'GET'):return
        path=self.path.split('?',1)[0]
        try:
            if (path.startswith('/api/hardware/') or path.startswith('/api/replays')) and (
                    not self.is_local() or self.headers.get('Sec-Fetch-Site')=='cross-site'):
                return self.json(dict(error='该功能仅限本机访问。'),403)
            if path=='/api/replays':
                return self.json(dict(runs=self.server.replays.list() if self.server.replays else []))
            replay_path=re.fullmatch(r'/api/replays/([A-Za-z0-9_-]{1,80})(?:/frames/(\d{1,6}))?',path)
            if replay_path and self.server.replays:
                run_id,index=replay_path.groups()
                try:
                    if index is None:
                        return self.json(self.server.replays.load(run_id))
                    image,format=self.server.replays.frame(run_id,int(index))
                    return self.send(image,'image/jpeg' if format=='jpeg' else 'application/octet-stream')
                except (FileNotFoundError,IndexError,KeyError,ValueError):
                    return self.json(dict(error='此回放或画面不存在。'),404)
            if path=='/api/hardware/ports':return self.json(serial_ports())
            if path=='/api/hardware/state':return self.json(self.server.hardware.snapshot())
            if path=='/api/hardware/log.csv':
                return self.send('\ufeff'+self.server.hardware.csv(),'text/csv; charset=utf-8')
            if path==WORKSPACE_TEMPLATE:
                from workspace_controller import workspace_template
                return self.json(dict(files=workspace_template()))
            with self.server.lock:
                if path=='/api/sim/telemetry':
                    rows=getattr(self.server.sim,'samples',self.server.sim.history)
                    stride=max(1,(len(rows)+1799)//1800)
                    return self.json(dict(samples=[dict(elapsed_ms=round(row['time_s']*1000),
                        left_m_s=row['left_m_s'],right_m_s=row['right_m_s']) for row in rows[::stride]]))
                if path=='/api/state':return self.json(self.server.sim.snapshot())
                if path=='/api/track':return self.json(self.server.sim.track.payload())
                if path=='/api/log.csv':return self.send('\ufeff'+self.server.sim.csv(),'text/csv; charset=utf-8')
            if path not in STATIC_FILES:return self.json(dict(error='Not found'),404)
            p=ROOT/STATIC_FILES[path]
            if path=='/example_controller.py' and getattr(self.server.sim,'drive_model',None)=='front_steer':
                p=APP_ROOT/'examples/controller.py'
            mime='text/plain; charset=utf-8' if path.startswith('/templates/') or p.suffix=='.md' else mimetypes.guess_type(p.name)[0]
            return self.send(p.read_bytes(),mime or 'application/octet-stream')
        except Exception as exc:self.json(dict(error=str(exc)),500)
    def is_local(self):
        return (self.client_address[0]=='127.0.0.1' and self.headers.get('Host') in
                (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'))

    def do_POST(self):
        if getattr(self.server,'plugins',None) and self.server.plugins.handle(self,'POST'):return
        path=self.path.split('?',1)[0]
        origin=self.headers.get('Origin')
        local_hosts=(f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')
        if ((origin and origin not in tuple('http://'+host for host in local_hosts))
                or self.headers.get('Sec-Fetch-Site')=='cross-site'):
            return self.json(dict(error='只接受同源本地请求。'),403)
        if (path==WORKSPACE_RUN or path.startswith('/api/hardware/')) and not self.is_local():
            return self.json(dict(error='该功能仅限本机访问。'),403)
        try:
            size=int(self.headers.get('Content-Length','0'))
            if size<0 or size>(3_000_000 if path in (WORKSPACE_RUN,"/api/import") else 800_000):
                return self.json(dict(error='请求过大。'),413)
            data=json.loads(self.rfile.read(size)or'{}')
            if not isinstance(data,dict):raise ValueError('请求必须是 JSON 对象。')
            if path=='/api/hardware/connect':
                source=data.get('source','serial')
                if source not in ('serial','demo'):raise ValueError('无效的遥测来源。')
                return self.json(self.server.hardware.connect(data.get('port'),data.get('baud',115200),demo=source=='demo'))
            if path=='/api/hardware/disconnect':
                self.server.hardware.close()
                return self.json(self.server.hardware.snapshot())
            if path=='/api/hardware/record/start':
                return self.json(self.server.hardware.start_recording())
            if path=='/api/hardware/record/stop':
                return self.json(self.server.hardware.stop_recording())
            with self.server.lock:
                if path=='/api/collision-test':
                    return self.json(self.server.sim.prepare_collision_test(data.get('scenario'),data.get('speed_m_s')))
                if path==WORKSPACE_RUN:
                    return self.json(self.server.sim.run_workspace(data.get('files'),data.get('config',{})))
                if path=='/api/reset':return self.json(self.server.sim.reset(data))
                if path=='/api/step':return self.json(self.server.sim.step(data.get('ticks',10)))
                if path=='/api/import':
                    code=base64.b64decode(data['base64'],validate=True)
                    return self.json(self.server.sim.import_python(data.get('filename','controller.py'),code))
                if path=='/api/stop':
                    return self.json(self.server.sim.stop())
            return self.json(dict(error='Not found'),404)
        except(ValueError,RuntimeError,TypeError,KeyError,SyntaxError)as exc:self.json(dict(error=str(exc)),400)
        except Exception as exc:self.json(dict(error=str(exc)),500)


class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,track,*,replay_dir=None,unified=False,plugin_dir=None):
        super().__init__(address,Handler)
        try:
            self.replays=ReplayStore(replay_dir) if replay_dir is not None else None
            self.track=track
            self.plugins=None
            self.lock=threading.RLock()
            if unified:
                from integrations.unified import UnifiedSimulator,UnifiedAdapter
                from gatecar_plugins import PluginRuntime
                from gatecar_plugins.paths import profile_root
                self.sim=UnifiedSimulator(track,self.replays)
                self.plugins=PluginRuntime(UnifiedAdapter(lambda handler:self.sim),
                                           plugin_dir or profile_root('unified',BUILD_ROOT.parent),self.lock)
                self.sim.runtime=self.plugins
                self.sim.reset()
            else:self.sim=Simulator(track,self.replays)
            self.hardware=Telemetry(store=self.replays)
        except BaseException:
            super().server_close()
            raise
    def server_close(self):
        try:
            if self.plugins:self.plugins.close()
            self.hardware.close()
            self.sim.close()
            if self.replays:
                self.replays.close()
        finally:
            super().server_close()

    def service_actions(self):
        if self.plugins:self.plugins.expire()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--map',type=Path,default=ROOT/'data/course.json')
    parser.add_argument('--port',type=int,default=8890);parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--replay-dir',type=Path,default=BUILD_ROOT/'replays')
    args=parser.parse_args()
    if not args.map.is_file():raise SystemExit('缺少统一地图JSON：'+str(args.map))
    track=Track(args.map);server=None
    for port in range(args.port,args.port+10):
        try:server=Server(('127.0.0.1',port),track,replay_dir=args.replay_dir,unified=True);break
        except OSError:continue
    if server is None:raise SystemExit('本地端口被占用，请指定--port。')
    url=f'http://127.0.0.1:{server.server_port}'
    (ROOT/'server_status.json').write_text(json.dumps(dict(url=url,started=time.time(),map=str(args.map)),ensure_ascii=False),encoding='utf8')
    print('THREEWHEEL_SIMULATOR_READY',url,flush=True)
    if not args.no_browser:threading.Timer(.7,lambda:webbrowser.open(url)).start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=='__main__':main()
