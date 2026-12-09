import copy
import json
from pathlib import Path
import time

import pytest

from gatecar_plugins.scenario_plugins import normalize_import
from threewheel.server import Server
from track import Track

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def app(tmp_path):
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'profile',replay_dir=tmp_path/'replays') as app:yield app


def install(app,identifier='controller-shared'):
    app.plugins.plugins.install(normalize_import(ROOT/'examples/plugins'/identifier))
    app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable(identifier)
    return app.plugins.plugins.plugin_root/identifier


def source(app,text):
    values={};exec((ROOT/'examples/plugins/controller-shared/entry.py').read_text(encoding='utf-8'),values)
    # Keep the live service identity stable; reload is tested separately below.
    offer=app.plugins.kernel.root.services('controller.')['controller.shared']['value']
    offer['source']=text


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_select_run_reset_switch_and_disable_closes_process(app,model):
    app.sim.reset({'drive_model':model})
    install(app)
    app.plugins.controllers.select(app.sim,'controller.shared',{'speed_m_s':.2,'gain':0})
    prepared=app.plugins.controllers.current
    process=prepared.controller.worker.process
    state=app.sim.step(20)
    assert state['error']=='' and state['state']['speed_m_s']>0
    app.sim.reset()
    assert not process.is_alive()
    assert app.plugins.controllers.current is not prepared
    current=app.plugins.controllers.current.controller.worker.process
    assert app.plugins.plugin_host.disable('controller-shared')
    assert not current.is_alive()
    assert app.plugins.controllers.selection is None
    assert app.sim._status()=='stopped'
    assert app.sim.vl==app.sim.vr==0


def test_shared_controller_cross_model_releases_inactive_worker(app):
    install(app)
    app.plugins.controllers.select(app.sim,'controller.shared')
    old=app.plugins.controllers.current.controller.worker.process
    app.sim.reset({'drive_model':'front_steer'})
    assert not old.is_alive() and app.sim.differential.controller is None
    assert app.sim.step(4)['error']==''
    old=app.plugins.controllers.current.controller.worker.process
    app.sim.reset({'drive_model':'differential'})
    assert not old.is_alive() and app.sim.legacy.user_controller is None
    assert app.sim.step(4)['error']==''


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_failed_initialization_keeps_previous_running_worker(app,model):
    app.sim.reset({'drive_model':model});install(app)
    app.plugins.controllers.select(app.sim,'controller.shared')
    app.sim.step(4)
    old=app.plugins.controllers.current
    before=(app.sim.time,app.sim.x,copy.deepcopy(app.plugins.controllers.selection))
    source(app,"def reset(config): raise RuntimeError('candidate reset failed')\ndef step(sensors,state): return {}\n")
    with pytest.raises(RuntimeError,match='candidate reset failed'):app.plugins.controllers.select(app.sim,'controller.shared')
    assert app.plugins.controllers.current is old
    assert old.controller.worker.process.is_alive()
    assert (app.sim.time,app.sim.x,app.plugins.controllers.selection)==before
    assert app.sim.step(4)['error']==''


@pytest.mark.parametrize('model',['differential','front_steer'])
@pytest.mark.parametrize('broken',['timeout','range'])
def test_runtime_failure_stops_names_controller_and_releases_worker(app,model,broken):
    app.sim.reset({'drive_model':model});install(app)
    if broken=='timeout':text='def step(sensors,state):\n while True: pass\n'
    else:
        field='left_speed_m_s' if model=='differential' else 'speed_m_s'
        text=f'def step(sensors,state): return {{{field!r}: 100, "enabled": True}}\n'
    source(app,text);app.plugins.controllers.select(app.sim,'controller.shared')
    process=app.plugins.controllers.current.controller.worker.process
    start=time.monotonic();state=app.sim.step(1)
    assert time.monotonic()-start<5
    assert state['status']=='stopped' and 'controller.shared' in state['error']
    assert app.sim.vl==app.sim.vr==0 and not process.is_alive()


def test_compatibility_and_invalid_parameters_preserve_selection(app):
    install(app,'controller-steering');install(app)
    app.plugins.controllers.select(app.sim,'controller.shared')
    old=app.plugins.controllers.current
    with pytest.raises(ValueError,match='适用车型'):app.plugins.controllers.select(app.sim,'controller.controller-steering')
    with pytest.raises(ValueError):app.plugins.controllers.select(app.sim,'controller.shared',{'gain':999})
    assert app.plugins.controllers.current is old and old.controller.worker.process.is_alive()


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_workspace_controller_plugin_and_failed_build(app,model):
    from workspace_controller import find_compiler
    if not find_compiler():pytest.skip('Compiler unavailable')
    app.sim.reset({'drive_model':model});install(app,'controller-workspace')
    app.plugins.controllers.select(app.sim,'controller.workspace',{'gain':0,'speed_m_s':.2})
    assert app.sim.step(20)['error']==''
    assert app.sim.telemetry()['speed_m_s']>0
    old=app.plugins.controllers.current
    value=app.plugins.kernel.root.services('controller.')['controller.workspace']['value']
    value['files']=[dict(path='bad.c',text='syntax error')]
    with pytest.raises(RuntimeError):app.plugins.controllers.select(app.sim,'controller.workspace')
    assert app.plugins.controllers.current is old
    assert app.sim.step(4)['error']==''


def test_manual_import_detaches_plugin_but_failed_import_keeps_it(app):
    install(app);app.plugins.controllers.select(app.sim,'controller.shared')
    old=app.plugins.controllers.current
    with pytest.raises(SyntaxError):app.sim.import_python('bad.py',b'def invalid syntax')
    assert app.plugins.controllers.current is old
    app.sim.import_python('manual.py',b'def step(sensors,state): return {"left_speed_m_s":0,"right_speed_m_s":0,"enabled":True}')
    assert app.plugins.controllers.selection is None and old.controller.closed
    assert app.sim.step(4)['error']==''


def test_replay_records_controller_scene_and_sensor_configuration(app):
    install(app);app.plugins.controllers.select(app.sim,'controller.shared',{'gain':0})
    app.sim.step(4);app.sim.stop()
    metadata=app.replays.list()[0]['metadata']
    assert metadata['controller_plugin']['service']=='controller.shared'
    assert metadata['controller_plugin']['parameters']=={'gain':0,'speed_m_s':.3}
    assert metadata['controller_plugin']['sha256']
    assert 'scene_plugin' in metadata and 'sensor_pipeline' in metadata


def test_scaffold_controller_can_be_installed(app,tmp_path):
    from tools.create_plugin import create
    folder=create('my-control',tmp_path,api='v2',kind='controller')
    app.plugins.plugins.install(normalize_import(folder));app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('my-control')
    app.plugins.controllers.select(app.sim,'controller.my-control')
    assert app.sim.step(4)['error']==''


def test_incompatible_algorithm_rejects_execution_but_allows_demo_vehicle_switch(app):
    install(app,'controller-differential')
    app.plugins.controllers.select(app.sim,'controller.controller-differential')
    previous=app.plugins.controllers.current
    process=previous.controller.worker.process
    with pytest.raises(ValueError,match='适用车型'):app.sim.reset({'drive_model':'front_steer','mode':'user_code'})
    assert app.sim.drive_model=='differential' and process.is_alive()
    app.sim.reset({'drive_model':'front_steer','mode':'demo'})
    assert app.sim.drive_model=='front_steer' and app.plugins.controllers.selection is None
    assert not process.is_alive()


@pytest.mark.parametrize('model',['differential','front_steer'])
@pytest.mark.parametrize('mode',['demo','manual'])
def test_reload_keeps_non_algorithm_mode_and_failure_stops(app,model,mode):
    app.sim.reset({'drive_model':model});path=install(app)
    app.plugins.controllers.select(app.sim,'controller.shared')
    app.sim.reset({'mode':mode})
    process=app.plugins.controllers.current.controller.worker.process
    assert app.plugins.plugin_host.reload('controller-shared')
    assert app.sim.config['mode']==mode and not process.is_alive()
    process=app.plugins.controllers.current.controller.worker.process
    (path/'entry.py').write_text('def setup(ctx): raise RuntimeError("broken reload")',encoding='utf-8')
    assert not app.plugins.plugin_host.reload('controller-shared')
    assert not process.is_alive() and app.plugins.controllers.selection is None
    assert app.sim._status()=='stopped'


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_algorithm_consumes_delayed_sensor_chain(app,model):
    app.sim.reset({'drive_model':model});install(app);install(app,'camera-delay')
    app.plugins.sensors.configure(app.sim,[dict(service='sensor.camera-delay',parameters=dict(delay_ms=100,dropout=0))])
    app.plugins.controllers.select(app.sim,'controller.shared',{'gain':0,'speed_m_s':.2})
    app.sim.step(20)
    assert app.sim.telemetry()['speed_m_s']==0
    assert not app.plugins.sensors.session.latest
    app.sim.step(4)
    assert app.sim.telemetry()['speed_m_s']>0
    assert app.plugins.sensors.session.latest['camera']['sampled_at_s']==0


@pytest.mark.parametrize('action',['disable','reload'])
def test_one_provider_unloads_scene_sensor_and_controller_together(app,action):
    directory=app.plugins.plugins.plugin_root/'combo-plugin';directory.mkdir(parents=True)
    values={};exec((ROOT/'examples/plugins/controller-shared/entry.py').read_text(encoding='utf-8'),values)
    source_text=(ROOT/'examples/plugins/controller-shared/entry.py').read_text(encoding='utf-8')
    source_text+='''
_controller_setup=setup
class Pass:
 def process(self,packet,now): return packet
def setup(ctx):
 _controller_setup(ctx)
 ctx.provide('sensor.combo', {'schema':'gatecar.sensor.processor.v1','name':'combo','sensor':'gyro','create':lambda context:Pass()})
 ctx.provide('scene.combo', {'schema':'gatecar.scene.v1','name':'combo','data':{'units':'m','route':{'points':[[1,1],[4,1],[4,4],[1,4],[1,1]],'closed':True},'road_width_m':.6,'features':[]}})
'''
    (directory/'entry.py').write_text(source_text,encoding='utf-8')
    manifest=dict(schema='gatecar.plugin.v2',id='combo-plugin',name='combo',version='1.0.0',entry='entry.py',
                  provides=[dict(name=name,version='1.0.0') for name in ('controller.shared','sensor.combo','scene.combo')],inject=[])
    (directory/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
    host=app.plugins.plugin_host;host.rescan();assert host.enable('combo-plugin')
    app.plugins.scenes.select(app.sim,'scene.combo')
    app.plugins.sensors.configure(app.sim,[dict(service='sensor.combo')])
    app.plugins.controllers.select(app.sim,'controller.shared')
    process=app.plugins.controllers.current.controller.worker.process
    app.sim.step(4)
    assert getattr(host,action)('combo-plugin')
    if action=='reload':
        assert not process.is_alive()
        assert app.plugins.controllers.selection and app.plugins.sensors.selection and app.plugins.scenes.selected
        assert app.sim.step(4)['error']==''
        assert host.disable('combo-plugin')
    assert app.plugins.controllers.selection is None
    assert app.plugins.sensors.selection==[]
    assert app.plugins.scenes.selected is None
    assert app.sim.track is app.sim.original_track
    assert not process.is_alive() and app.sim._status()=='stopped'
