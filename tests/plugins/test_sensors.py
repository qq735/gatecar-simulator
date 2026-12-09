import copy
import json
import http.client
import threading
from pathlib import Path

import pytest

from gatecar_plugins.scenario_plugins import normalize_import
from threewheel.server import Server
from track import Track

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def app(tmp_path):
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'profile',replay_dir=tmp_path/'replays') as app:
        yield app


def install(app,identifier):
    app.plugins.plugins.install(normalize_import(ROOT/'examples/plugins'/identifier))
    app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable(identifier)
    return app.plugins.plugins.plugin_root/identifier


def chain(service,**parameters):return [dict(service='sensor.'+service,parameters=parameters)]


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_camera_delay_delivers_original_timestamp_and_frame_id(app,model):
    app.sim.reset({'drive_model':model})
    install(app,'camera-delay')
    app.plugins.sensors.configure(app.sim,chain('camera-delay',delay_ms=40,dropout=0))
    app.sim.reset({'mode':'demo','camera_delay_ms':0})
    app.sim.step(8)
    assert app.plugins.sensors.session.latest=={}
    assert not app.sim.camera_frame_new
    app.sim.step(1)
    assert app.sim.camera_frame_new
    sample=app.plugins.sensors.session.latest['camera']
    assert sample['sampled_at_s']==0
    assert sample['delivered_at_s']==pytest.approx(.04)
    assert app.sim.camera_capture_time_s==0
    assert sample['sample_id']==1
    assert app.sim._gray().max()>128
    app.sim.step(4)
    assert app.plugins.sensors.session.latest['camera']['sample_id']==2
    assert app.sim.camera_capture_time_s==pytest.approx(.02)


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_seed_reset_and_dropout_reproducibility(app,model):
    app.sim.reset({'drive_model':model})
    install(app,'camera-delay');install(app,'gyro-noise')
    app.plugins.sensors.configure(app.sim,chain('camera-delay',delay_ms=20,dropout=.4)+chain('gyro-noise',bias_deg_s=2,std_deg_s=1))
    def samples():
        app.sim.reset({'mode':'demo','seed':42})
        values=[]
        for _ in range(30):
            app.sim.step(1)
            session=app.plugins.sensors.session
            values.append((session.latest['gyro']['value'],session.latest.get('camera',{}).get('sample_id'),app.sim.camera_frame_new))
        return values
    first=samples()
    assert first==samples()
    assert len({v[0] for v in first})>5
    assert len({v[1] for v in first})>2


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_python_controller_consumes_processed_gyro(app,model):
    app.sim.reset({'drive_model':model})
    install(app,'gyro-noise')
    app.plugins.sensors.configure(app.sim,chain('gyro-noise',bias_deg_s=5,std_deg_s=0))
    source=b'''def reset(config): return {}
def step(sensors,state):
 return {'speed_m_s':0.,'steer_deg':0.,'left_speed_m_s':0.,'right_speed_m_s':0.,'fan':(sensors['gyro_z_deg_s']+20)/100,'enabled':True}
'''
    if model=='differential':source=source.replace(b"'speed_m_s':0.,'steer_deg':0.,",b'')
    else:source=source.replace(b"'left_speed_m_s':0.,'right_speed_m_s':0.,",b'')
    app.sim.import_python('sensor_reader.py',source)
    state=app.sim.step(4)
    assert state['error']==''
    # Preserve each legacy controller API's established sign convention.
    assert app.sim.telemetry()['fan_command']==pytest.approx(.25 if model=='differential' else .15,abs=.002)
    assert app.plugins.sensors.session.latest['gyro']['value']==pytest.approx(5)


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_all_frames_dropped_reset_disable_and_reload_release_pending_frames(app,model):
    app.sim.reset({'drive_model':model})
    path=install(app,'camera-delay')
    app.plugins.sensors.configure(app.sim,chain('camera-delay',delay_ms=100,dropout=1))
    app.sim.step(20)
    assert app.plugins.sensors.session.latest=={}
    assert not app.sim.camera_frame_new
    app.plugins.sensors.configure(app.sim,chain('camera-delay',delay_ms=100,dropout=0))
    app.sim.step(10)
    assert not app.plugins.sensors.session.latest
    app.sim.reset()
    app.sim.step(10)
    assert not app.plugins.sensors.session.latest
    assert app.plugins.plugin_host.reload('camera-delay')
    assert app.sim.time==0
    app.sim.step(10)
    assert not app.plugins.sensors.session.latest
    assert app.plugins.plugin_host.disable('camera-delay')
    assert app.plugins.sensors.selection==[]
    assert app.sim.time==0
    app.sim.step(1)
    assert app.sim.camera_frame_new


def test_invalid_parameters_or_geometry_reset_preserve_running_pipeline(app):
    install(app,'gyro-noise')
    app.plugins.sensors.configure(app.sim,chain('gyro-noise',bias_deg_s=1,std_deg_s=1))
    app.sim.step(4)
    before=(app.sim.time,app.sim.track,app.plugins.sensors.session,copy.deepcopy(app.plugins.sensors.selection))
    with pytest.raises(ValueError):app.plugins.sensors.configure(app.sim,chain('gyro-noise',std_deg_s=-1))
    assert (app.sim.time,app.sim.track,app.plugins.sensors.session,app.plugins.sensors.selection)==before
    app.plugins.plugin_host._provides['filter:route:bad']=lambda sim,data:dict(points=[[0,0]],closed=True)
    with pytest.raises(ValueError):app.sim.reset()
    assert (app.sim.time,app.sim.track,app.plugins.sensors.session,app.plugins.sensors.selection)==before
    assert not app.plugins.sensors.session.closed


def test_replay_records_order_versions_parameters_and_seed(app):
    install(app,'gyro-noise');install(app,'camera-delay')
    expected=chain('camera-delay',delay_ms=40)+chain('gyro-noise',bias_deg_s=2)
    app.plugins.sensors.configure(app.sim,expected)
    app.sim.step(4);app.sim.stop()
    run=app.replays.list()[0]
    # Store format exposes the source metadata in run.json.
    raw=json.loads((app.replays.path/run['id']/'run.json').read_text(encoding='utf-8'))
    pipeline=raw['metadata']['sensor_pipeline']
    assert [row['service'] for row in pipeline]==['sensor.camera-delay','sensor.gyro-noise']
    assert pipeline[0]['parameters']=={'delay_ms':40,'dropout':0}
    assert pipeline[1]['parameters']=={'bias_deg_s':2,'std_deg_s':.5}
    assert all(row['plugin_version']=='1.0.0' and row['seed'].isdigit() for row in pipeline)


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_bad_processor_output_stops_and_names_plugin(app,model):
    app.sim.reset({'drive_model':model})
    path=install(app,'gyro-noise')
    source=path/'entry.py'
    source.write_text(source.read_text(encoding='utf-8').replace("packet['value']+=self.bias+self.rng.gauss(0,self.std)","packet['value']=float('nan')"),encoding='utf-8')
    assert app.plugins.plugin_host.reload('gyro-noise')
    app.plugins.sensors.configure(app.sim,chain('gyro-noise'))
    state=app.sim.step(1)
    assert state['status']=='stopped'
    assert 'gyro-noise' in state['error'] and 'gyro' in state['error']
    assert app.sim.vl==app.sim.vr==0
    app.plugins.sensors.configure(app.sim,[])
    assert app.sim.step(1)['status']=='running'


def test_instances_have_independent_random_state(app,tmp_path):
    install(app,'gyro-noise')
    app.plugins.sensors.configure(app.sim,chain('gyro-noise',std_deg_s=2))
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'second-profile') as other:
        install(other,'gyro-noise')
        other.plugins.sensors.configure(other.sim,chain('gyro-noise',std_deg_s=2))
        app.sim.step(1);other.sim.step(1)
        assert app.plugins.sensors.session.latest['gyro']['value']==other.plugins.sensors.session.latest['gyro']['value']
        app.sim.step(12)
        other.sim.step(1)
        expected=other.plugins.sensors.session.latest['gyro']['value']
        app.sim.reset();app.sim.step(2)
        assert app.plugins.sensors.session.latest['gyro']['value']==expected


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_controller_import_clears_pending_samples_and_failed_import_keeps_session(app,model):
    app.sim.reset({'drive_model':model})
    install(app,'camera-delay')
    app.plugins.sensors.configure(app.sim,chain('camera-delay',delay_ms=100))
    app.sim.step(10)
    old=app.plugins.sensors.session
    with pytest.raises((SyntaxError,RuntimeError)):app.sim.import_python('bad.py',b'def syntax error')
    assert app.plugins.sensors.session is old and not old.closed
    controls="'left_speed_m_s':0,'right_speed_m_s':0" if model=='differential' else "'speed_m_s':0,'steer_deg':0"
    source=("def step(sensors,state): return {"+controls+",'enabled':True}\n").encode()
    app.sim.import_python('hold.py',source)
    assert old.closed
    app.sim.step(10)
    assert app.sim.time==pytest.approx(.05)
    assert not app.plugins.sensors.session.latest


def test_generated_sensor_template_is_a_usable_service(app,tmp_path):
    from tools.create_plugin import create
    source=create('test-gyro',tmp_path/'source',api='v2',kind='sensor')
    app.plugins.plugins.install(normalize_import(source));app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('test-gyro')
    app.plugins.sensors.configure(app.sim,chain('test-gyro',bias_deg_s=3,std_deg_s=0))
    app.sim.step(1)
    assert app.plugins.sensors.session.latest['gyro']['value']==3


def test_processor_order_is_explicit_and_changes_results(app):
    from gatecar_kernel import Plugin,Service
    class Scale:
        def process(self,packet,now):
            if packet:packet['value']*=2
            return packet
    descriptor=dict(schema='gatecar.sensor.processor.v1',name='Scale',sensor='gyro',create=lambda ctx:Scale())
    app.plugins.kernel.root.register(Plugin('gyro-scale',lambda ctx:ctx.provide('sensor.scale',descriptor),provides=(Service('sensor.scale'),)))
    app.plugins.kernel.root.enable('gyro-scale')
    install(app,'gyro-noise')
    bias=chain('gyro-noise',bias_deg_s=3,std_deg_s=0);scale=chain('scale')
    app.plugins.sensors.configure(app.sim,bias+scale);app.sim.step(1)
    assert app.plugins.sensors.session.latest['gyro']['value']==6
    app.plugins.sensors.configure(app.sim,scale+bias);app.sim.step(1)
    assert app.plugins.sensors.session.latest['gyro']['value']==3


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_c_workspace_receives_processed_gyro_and_delayed_full_size_frames(app,model):
    from workspace_controller import find_compiler
    if not find_compiler():pytest.skip('C compiler unavailable')
    app.sim.reset({'drive_model':model})
    install(app,'gyro-noise');install(app,'camera-delay')
    app.plugins.sensors.configure(app.sim,chain('gyro-noise',bias_deg_s=5,std_deg_s=0)+chain('camera-delay',delay_ms=40))
    app.sim.step(5)
    source='''#include "gatecar_api_v2.h"
void gatecar_reset(void) {}
void gatecar_step(const GateCarInputV2 *i, GateCarOutputV2 *o) {
 o->enabled=1; o->speed_m_s=0; o->steer_deg=0;
 o->fan=(i->gyro_z_deg_s+20)/100;
}
'''
    app.sim.run_workspace([{'path':'reader.c','text':source}],{})
    app.sim.step(8)
    assert not app.plugins.sensors.session.latest.get('camera')
    state=app.sim.step(1)
    assert state['error']==''
    camera=app.plugins.sensors.session.latest['camera']
    assert camera['sampled_at_s']==0 and camera['delivered_at_s']==pytest.approx(.04)
    assert app.sim.telemetry()['fan_command']==pytest.approx(.25,abs=.002)
    assert app.sim.workspace_vision['frame_id']==1
    assert app.sim.workspace_vision['capture_time_s']==0
    assert camera['value']['width']==(188 if model=='differential' else 80)


def test_http_configure_diagnostics_and_same_origin_guard(app):
    install(app,'gyro-noise')
    thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
    def request(path,body=None,origin=None,host=None):
        conn=http.client.HTTPConnection('127.0.0.1',app.server_port,timeout=10)
        headers={'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        if host:headers['Host']=host
        conn.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),headers)
        response=conn.getresponse();data=json.loads(response.read());conn.close()
        return response.status,data
    try:
        assert request('/api/plugin-sensors')[1]['selection']==[]
        assert request('/api/plugin-sensors/configure',{'chain':chain('gyro-noise',bias_deg_s=6)})[0]==200
        app.sim.step(2)
        status,data=request('/api/plugin-sensors')
        assert status==200 and data['latest']['gyro']['sampled_at_s']==.005
        assert 'value' not in data['latest']['gyro']
        assert request('/api/plugin-sensors/configure',{'chain':chain('gyro-noise',bias_deg_s=1000)})[0]==400
        assert request('/api/plugin-sensors/configure',{'chain':[]},'https://example.com')[0]==403
        assert request('/api/plugin-sensors',origin='https://example.com')[0]==403
        assert request('/api/plugin-sensors',host='evil.example')[0]==403
        assert request('/api/plugin-sensors/configure',{'chain':[]},origin='http://evil.example',host='evil.example')[0]==403
        assert request('/api/plugin-sensors')[1]['selection'][0]['parameters']['bias_deg_s']==6
    finally:app.shutdown();thread.join(5)


def test_candidate_resources_close_on_failed_reset_and_old_session_keeps_running(app,tmp_path):
    from gatecar_kernel import Plugin,Service
    handles=[]
    class Resource:
        def __init__(self):
            self.handle=(tmp_path/'resource.txt').open('a',encoding='utf-8');handles.append(self.handle)
        def process(self,packet,now):return packet
        def close(self):self.handle.close()
    spec=dict(schema='gatecar.sensor.processor.v1',name='Resource',sensor='gyro',create=lambda ctx:Resource())
    root=app.plugins.kernel.root
    root.register(Plugin('resource-sensor',lambda ctx:ctx.provide('sensor.resource',spec),provides=(Service('sensor.resource'),)))
    root.enable('resource-sensor')
    app.plugins.sensors.configure(app.sim,chain('resource'))
    assert not handles[-1].closed
    app.plugins.plugin_host._provides['filter:route:invalid']=lambda sim,data:dict(points=[[0,0]],closed=True)
    with pytest.raises(ValueError):app.sim.reset()
    assert handles[-1].closed and not handles[-2].closed
    app.plugins.plugin_host._provides.pop('filter:route:invalid')
    app.sim.step(1)
    assert app.sim._status()=='running'
    app.plugins.sensors.configure(app.sim,[])
    assert all(handle.closed for handle in handles)


@pytest.mark.parametrize('mutation',["packet['sampled_at_s']=now+1", "packet['sample_id']+=1", "packet['value']=float('inf')"])
def test_invalid_sample_provenance_or_value_is_attributed_to_processor(app,mutation):
    path=install(app,'gyro-noise')
    source=path/'entry.py'
    source.write_text(source.read_text(encoding='utf-8').replace("packet['value']+=self.bias+self.rng.gauss(0,self.std)",mutation.replace('now','now_s')),encoding='utf-8')
    assert app.plugins.plugin_host.reload('gyro-noise')
    app.plugins.sensors.configure(app.sim,chain('gyro-noise'))
    state=app.sim.step(1)
    assert state['status']=='stopped' and 'sensor.gyro-noise' in state['error']
