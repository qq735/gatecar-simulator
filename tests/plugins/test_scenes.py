import copy
import http.client
import json
import shutil
import threading
from pathlib import Path

import numpy as np
import pytest

from gatecar_plugins.scenario_plugins import normalize_import
from threewheel.server import Server
from track import Track

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def app(tmp_path):
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'plugins',replay_dir=tmp_path/'replays') as server:
        yield server


def install(app, identifier='scene-room', *, scene=None, requires=None):
    directory = app.plugins.data_root/'sources'/identifier
    shutil.copytree(ROOT/'examples/plugins/scene-room',directory)
    manifest = json.loads((directory/'gatecar-plugin.json').read_text(encoding='utf-8'))
    manifest.update(id=identifier, provides=[dict(name='scene.'+identifier,version='1.0.0')])
    if requires is not None:manifest['requires']=requires
    (directory/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
    if scene is None:
        source=(ROOT/'examples/plugins/scene-room/entry.py').read_text(encoding='utf-8')
        source=source.replace("'scene.room'",repr('scene.'+identifier))
    else:
        source='def setup(ctx): ctx.provide('+repr('scene.'+identifier)+', '+repr(scene)+')\n'
    (directory/'entry.py').write_text(source,encoding='utf-8')
    app.plugins.plugins.install(normalize_import(directory))
    app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable(identifier)
    return app.plugins.plugins.plugin_root/identifier


def document():
    values={}
    source=(ROOT/'examples/plugins/scene-room/entry.py').read_text(encoding='utf-8')
    exec(source,values)
    class Context:
        def provide(self,name,value):self.value=value
    ctx=Context();values['setup'](ctx)
    return ctx.value


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_install_select_drive_camera_and_collision_then_disable(app,model):
    app.sim.reset({'drive_model':model})
    original=app.sim.track.length
    install(app)
    assert app.sim.track.length==original  # Enabling does not choose a scene.
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    assert app.sim.track.length==pytest.approx(12)
    assert app.sim.track.start['x_m']==1.3
    assert len([f for f in app.sim.track.features if f['kind']=='obstacle'])==3
    app.sim.reset({'mode':'manual','manual_left_m_s':.3,'manual_right_m_s':.3,'camera_noise':0})
    assert app.sim.step(20)['state']['time_s']==.1
    assert app.sim.x>1.3
    assert app.sim._gray().max()>128
    # Camera adapters classify exactly the same world points, including cylinders,
    # zebra stripes, roads and ground; their native intrinsics remain distinct.
    xy=np.array([[1.8,1],[3,3],[3.3,1],[0,0]])
    expected=np.array([True,False,False,False])
    assert np.array_equal(app.sim.track.surface(xy[:,0],xy[:,1])>128,expected)
    if model=='front_steer':
        assert np.array_equal(app.sim.legacy.course.is_road(xy,.6,.6),expected)
    app.sim.kernel.x=3.;app.sim.kernel.y=3.
    app.sim.step(1)
    assert app.sim._status()=='collision'
    app.plugins.plugin_host.disable('scene-room')
    assert app.sim.track.length==pytest.approx(original)
    assert app.plugins.scenes.list()['selected'] is None
    assert '恢复内置' in app.plugins.scenes.notice


def test_explicit_selection_multiple_providers_reload_and_failure_recovery(app):
    first=install(app)
    install(app,'scene-other')
    assert len(app.plugins.scenes.list()['scenes'])==2
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    app.sim.step(4)
    app.plugins.scenes.select(app.sim,'scene.scene-other')
    assert app.plugins.scenes.selected['provider']=='scene-other'
    app.plugins.plugin_host.disable('scene-room')
    assert app.plugins.scenes.selected['provider']=='scene-other'
    # A broken replacement is explicitly reloaded; previous running plugin code
    # cannot remain selected after its provider has been disposed.
    other=first.parent/'scene-other'/'entry.py'
    other.write_text('def setup(ctx): raise RuntimeError("broken scene")\n',encoding='utf-8')
    assert not app.plugins.plugin_host.reload('scene-other')
    assert app.plugins.scenes.selected is None
    assert app.sim.track is app.sim.original_track


@pytest.mark.parametrize('change',[
    {'data':{'route':{'points':[[0,0]],'closed':True}}},
    {'requires':{'capabilities':['missing-required-capability']}},
    {'schema':'unknown'},
])
def test_bad_scene_selection_keeps_running_state(app,change):
    install(app)
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    app.sim.step(8)
    scene={**document(),**change}
    install(app,'scene-broken',scene=scene)
    before=(app.sim.track,app.sim.time,app.sim.x,copy.deepcopy(app.plugins.scenes.selected))
    with pytest.raises(ValueError):app.plugins.scenes.select(app.sim,'scene.scene-broken')
    assert (app.sim.track,app.sim.time,app.sim.x,app.plugins.scenes.selected)==before
    assert not next(row for row in app.plugins.scenes.list()['scenes'] if row['provider']=='scene-broken')['compatible']


def test_engine_requirements_block_switch_and_optional_capability_warns(app):
    scene=document()
    scene['requires']={'engines':['differential']}
    scene['optional_capabilities']=['magnetic']
    install(app,scene=scene)
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    assert app.plugins.scenes.selected['warnings']==['可选能力未提供：magnetic']
    app.sim.step(4)
    before=(app.sim.track,app.sim.time,app.sim.drive_model)
    with pytest.raises(ValueError,match='适用车型'):app.sim.reset({'drive_model':'front_steer'})
    assert (app.sim.track,app.sim.time,app.sim.drive_model)==before
    app.sim.clear_plugin()
    app.sim.reset({'drive_model':'front_steer'})
    with pytest.raises(ValueError,match='适用车型'):app.plugins.scenes.select(app.sim,'scene.scene-room')


@pytest.mark.parametrize('stage',['course','config','snapshot'])
def test_disable_recovers_even_when_old_filter_is_broken(app,stage):
    install(app)
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    app.plugins.plugin_host._provides['filter:'+stage+':bad']=lambda sim,data:None
    app.plugins.plugin_host.disable('scene-room')
    assert app.sim.track is app.sim.original_track
    assert app.plugins.scenes.selected is None


def test_http_scene_selection_and_unload(app):
    install(app)
    thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
    def request(path,body=None):
        conn=http.client.HTTPConnection('127.0.0.1',app.server_port,timeout=10)
        conn.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),{'Content-Type':'application/json'})
        response=conn.getresponse();data=json.loads(response.read());conn.close()
        return response.status,data
    try:
        assert request('/api/plugin-scenes')[1]['selected'] is None
        status,data=request('/api/plugin-scenes/select',{'service':'scene.scene-room'})
        assert status==200 and data['selected']['provider']=='scene-room'
        assert request('/api/plugin-scenes/select',{'service':'absent'})[0]==400
        assert request('/api/plugin-scenes')[1]['selected']['provider']=='scene-room'
        assert request('/api/plugin-unload',{})[0]==200
        assert request('/api/plugin-scenes')[1]['selected'] is None
    finally:app.shutdown();thread.join(5)


def test_scene_template_can_be_installed_and_selected(app,tmp_path):
    from tools.create_plugin import create
    path=create('my-course',tmp_path,api='v2',kind='scene')
    app.plugins.plugins.install(normalize_import(path))
    app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('my-course')
    app.plugins.scenes.select(app.sim,'scene.my-course')
    assert app.sim.track.length==pytest.approx(12)


def test_successful_reload_replaces_current_scene_and_refiltered_gate_posts(app):
    path=install(app)
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    app.sim.step(4)
    source=path/'entry.py'
    source.write_text(source.read_text(encoding='utf-8').replace("'road_width_m': .6","'road_width_m': .8"),encoding='utf-8')
    assert app.plugins.plugin_host.reload('scene-room')
    assert app.sim.track.width==.8 and app.sim.time==0
    assert app.plugins.scenes.selected['provider']=='scene-room'
    def widen_gate(sim,data):
        for feature in data['features']:
            if feature['kind']=='gate':feature['width_m']=1.
        return data
    app.plugins.plugin_host._provides['filter:course:gate']=widen_gate
    app.sim.reset()
    posts=[f for f in app.sim.track.features if '-post-' in f.get('id','')]
    assert sorted(f['centre'][1] for f in posts)==pytest.approx([.475,1.525])


def test_dependency_unload_resets_selected_scene(app):
    from gatecar_kernel import Plugin,Service
    root=app.plugins.kernel.root
    root.register(Plugin('scene-resource',lambda ctx:ctx.provide('scene-resource',{}),provides=(Service('scene-resource'),)))
    root.enable('scene-resource')
    path=install(app)
    app.plugins.plugin_host.disable('scene-room')
    manifest=json.loads((path/'gatecar-plugin.json').read_text(encoding='utf-8'))
    manifest['inject']=[dict(name='scene-resource',version='>=1.0.0')]
    (path/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
    app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('scene-room')
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    # Supported host operations also reconcile transitive dependency disposal.
    root.disable('scene-resource')
    app.plugins.plugin_host.rescan()
    assert app.plugins.scenes.selected is None
    assert app.sim.track is app.sim.original_track


@pytest.mark.parametrize('count',['x',1e9,0,-1,True,2.5])
def test_invalid_zebra_count_rejected_before_replacing_scene(app,count):
    scene=document()
    scene['data']['features'][-1]['count']=count
    install(app,scene=scene)
    before=(app.sim.track,app.sim.time)
    assert not app.plugins.scenes.list()['scenes'][0]['compatible']
    with pytest.raises(ValueError,match='count'):app.plugins.scenes.select(app.sim,'scene.scene-room')
    assert (app.sim.track,app.sim.time)==before


def test_optional_capability_warning_tracks_successful_vehicle_switch(app):
    scene=document();scene['optional_capabilities']=['magnetic']
    install(app,scene=scene)
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    assert app.plugins.scenes.selected['warnings']
    app.sim.reset({'drive_model':'front_steer'})
    assert app.plugins.scenes.selected['warnings']==[]
    app.sim.reset({'drive_model':'differential'})
    assert app.plugins.scenes.selected['warnings']==['可选能力未提供：magnetic']


def test_recovery_failure_stops_motion_and_explains_retry(app,monkeypatch):
    install(app)
    app.plugins.scenes.select(app.sim,'scene.scene-room')
    app.sim.step(4)
    # Exercise the exceptional native reset failure boundary; normal native
    # reset, geometry and collision paths are covered without substitutes above.
    original=app.sim.clear_plugin
    def unavailable():raise RuntimeError('native reset unavailable')
    monkeypatch.setattr(app.sim,'clear_plugin',unavailable)
    assert app.plugins.plugin_host.disable('scene-room')
    assert app.plugins.scenes.selected is None
    assert app.sim._status()=='stopped'
    assert 'native reset unavailable' in app.plugins.scenes.notice
    monkeypatch.setattr(app.sim,'clear_plugin',original)
    app.sim.clear_plugin()
    assert app.sim.track is app.sim.original_track
    assert app.plugins.scenes.notice==''
