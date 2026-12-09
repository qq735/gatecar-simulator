import json
import math
from pathlib import Path

import pytest

from gatecar_plugins.plugin_host import PluginHost
from gatecar_plugins.scenario_plugins import normalize_import
from threewheel.server import Server
from track import Track

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def app(tmp_path):
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'plugins',replay_dir=tmp_path/'replays') as server:
        yield server


def white_track():
    return normalize_import(dict(format='gatecar.track.v1',name='圆形插件赛道',width_m=.45,
        points=[[2*math.cos(t*math.tau/80),2*math.sin(t*math.tau/80)] for t in range(81)]))


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_track_load_camera_step_reset_and_filters(app,model):
    app.sim.reset({'drive_model':model})
    app.sim.load_plugin(white_track())
    assert app.sim.track.data['title']=='圆形插件赛道'
    app.sim.reset({'mode':'manual','manual_left_m_s':.2,'manual_right_m_s':.2})
    assert app.sim.step(8)['state']['speed_m_s']>0
    assert app.sim.track.length==pytest.approx(math.tau*2,rel=.01)
    assert app.sim._gray().max()>128
    stages=[]
    for stage in ('map','course','route'):
        def edit(sim,value,stage=stage):
            stages.append(stage)
            if stage=='course':value['road_width_m']=.6
            return value
        app.plugins.plugin_host._provides['filter:'+stage+':test']=edit
    app.sim.reset()
    assert stages==['map','course','route']
    assert app.sim.track.width==.6
    old=app.sim.track
    app.plugins.plugin_host._provides['filter:route:test']=lambda sim,route:dict(points=[[0,0]],closed=True)
    with pytest.raises(ValueError):app.sim.reset()
    assert app.sim.track is old
    assert app.sim.step(4)['state']['time_s']>0


def test_requirements_block_import_and_survive_library_normalization(tmp_path):
    directory=tmp_path/'plugins'/'mag-only';directory.mkdir(parents=True)
    manifest=dict(schema='gatecar.plugin.v1',id='mag-only',name='磁传感器',version='1.0.0',entry='entry.py',
                  requires=dict(engines=['front_steer'],capabilities=['magnetic']))
    (directory/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf8')
    marker=tmp_path/'executed'
    (directory/'entry.py').write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\ndef setup(host): host.log("enabled")\n',encoding='utf8')
    assert normalize_import(directory)['plugin']['requires']==manifest['requires']
    host=PluginHost(directory.parent,capabilities={'engine:capabilities':dict(active_engine='differential',magnetic=False)})
    try:
        assert not host.enable('mag-only')
        assert not marker.exists()
        host.update_capabilities(dict(active_engine='front_steer',magnetic=True))
        assert host.enable('mag-only')
        assert marker.exists()
        assert host.logs[-1]['message']=='enabled'
        host.update_capabilities(dict(active_engine='differential',magnetic=False))
        assert not host.list()[0]['enabled']
    finally:host.close()


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_scene_map_load_keeps_posts_cylinders_and_native_collision(app,model):
    data=dict(schema='gatecar.scenario.v1',id='scene-demo',name='门场地',kind='map',map=dict(
        version=1,name='门场地',width=4,height=4,gate_order=['gate-one'],objects=[
            dict(id='start-one',type='start',x=.6,y=2,angle=0),
            dict(id='gate-one',type='gate',x=2,y=2,angle=0,width=.6,height=.5),
            dict(id='cylinder-one',type='cylinder',x=3,y=3,radius=.1,height=.2)]))
    app.sim.reset({'drive_model':model})
    app.sim.load_plugin(normalize_import(data))
    assert len([f for f in app.sim.track.features if f['kind']=='obstacle'])==3
    app.sim.reset({'mode':'manual','manual_left_m_s':.4,'manual_right_m_s':.4})
    assert app.sim.step(4)['state']['time_s']==.02
    app.sim.kernel.x=3.;app.sim.kernel.y=3.
    if model=='front_steer':
        before=(app.sim.time,app.sim.progress,list(app.sim.legacy.gate_passes),len(app.sim.legacy.history),len(app.sim.legacy.trace))
    app.sim.step(1)
    assert app.sim._status()=='collision'
    if model=='front_steer':
        assert (app.sim.time,app.sim.progress,app.sim.legacy.gate_passes,len(app.sim.legacy.history),len(app.sim.legacy.trace))==before
        assert app.sim.vl==app.sim.vr==0


def test_reload_executes_new_source_even_same_size_and_timestamp(tmp_path):
    directory=tmp_path/'plugins'/'reload-demo';directory.mkdir(parents=True)
    (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id='reload-demo',name='重载',version='1.0.0',entry='entry.py')))
    source=directory/'entry.py'
    source.write_text('def setup(host): host.provide("answer", 1)\n')
    host=PluginHost(directory.parent)
    try:
        assert host.enable('reload-demo')
        source.write_text('def setup(host): host.provide("answer", 2)\n')
        assert host.reload('reload-demo')
        assert host.provides()['answer']==2
    finally:host.close()


def test_overlapping_providers_do_not_resurrect_disabled_plugin(tmp_path):
    root=tmp_path/'plugins'
    for identifier,value in [('provider-one',1),('provider-two',2)]:
        directory=root/identifier;directory.mkdir(parents=True)
        (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id=identifier,name=identifier,version='1.0.0',entry='entry.py')))
        (directory/'entry.py').write_text(f'def setup(host): host.provide("shared",{value},replace=True)\n')
    host=PluginHost(root,capabilities={'shared':0})
    try:
        assert host.enable('provider-one') and host.enable('provider-two')
        host.disable('provider-one')
        assert host.provides()['shared']==2
        host.disable('provider-two')
        assert host.provides()['shared']==0
    finally:host.close()


def test_declared_api_permissions_reject_and_roll_back(tmp_path):
    directory=tmp_path/'plugins'/'permission-demo';directory.mkdir(parents=True)
    (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id='permission-demo',name='权限',version='1.0.0',entry='entry.py',permissions=['command'])))
    (directory/'entry.py').write_text('def setup(host):\n host.command("ok","OK",lambda sim,args:None)\n host.provide("forbidden",True)\n')
    host=PluginHost(directory.parent)
    try:
        assert not host.enable('permission-demo')
        assert 'command:permission-demo/ok' not in host.provides()
        assert 'API 权限' in host.list()[0]['error']
        assert normalize_import(directory)['plugin']['permissions']==['command']
    finally:host.close()


def test_sparse_route_filter_can_drive_original_model(app):
    app.sim.reset({'drive_model':'front_steer'})
    app.plugins.plugin_host._provides['filter:course:sparse']=lambda sim,data:{
        'title':'Sparse','units':'m','route':{'points':[[0,0],[10,0],[10,10],[0,10],[0,0]],'closed':True},
        'road_width_m':.5,'features':[]}
    app.sim.reset({'mode':'manual','manual_left_m_s':.4,'manual_right_m_s':.4})
    for _ in range(10):app.sim.step(100)
    assert app.sim.x>.5
    assert app.sim._status()=='running'


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_restore_builtin_course_after_plugin(app,model):
    app.sim.reset({'drive_model':model})
    original=app.sim.track.length
    app.sim.load_plugin(white_track())
    assert app.sim.track.length!=pytest.approx(original)
    app.sim.clear_plugin()
    assert app.sim.track.length==pytest.approx(original)


@pytest.mark.parametrize('model',['differential','front_steer'])
@pytest.mark.parametrize('change',[
    {'room':{'vertices':[[0,0],[2,2],[0,2],[2,0]]}},
    {'features':[{'kind':'obstacle','centre':[0,0],'radius_m':-.1}]},
    {'features':[{'kind':'obstacle'}]},
])
def test_invalid_scene_geometry_rejected_before_reset(app,model,change):
    app.sim.reset({'drive_model':model})
    app.sim.load_plugin(white_track())
    app.sim.step(4)
    before=(app.sim.time,app.sim.x,app.sim.y,app.sim.track)
    app.plugins.plugin_host._provides['filter:course:invalid']=lambda sim,data:{**data,**change}
    with pytest.raises(ValueError):app.sim.reset()
    assert (app.sim.time,app.sim.x,app.sim.y,app.sim.track)==before


def test_empty_filter_exception_is_logged_without_stopping(app):
    def broken(sim,data):raise RuntimeError()
    app.plugins.plugin_host._provides['filter:course:empty']=broken
    app.sim.reset()
    assert app.plugins.plugin_host.errors[-1]['error']
    assert app.sim.step(4)['state']['time_s']==.02


def test_failed_geometry_does_not_reset_running_python_state(app):
    app.sim.reset({'drive_model':'front_steer'})
    app.sim.load_plugin(white_track())
    source=b'''def reset(config): return {'counter':0}
def step(sensors,state):
 state['counter']+=1
 return {'speed_m_s':0.,'steer_deg':0.,'fan':state['counter']/100.,'enabled':True}
'''
    app.sim.import_python('controller.py',source)
    app.sim.step(4)
    before=app.sim.legacy.output['fan_command']
    app.plugins.plugin_host._provides['filter:route:invalid']=lambda sim,data:dict(points=[[0,0]],closed=True)
    with pytest.raises(ValueError):app.sim.reset()
    app.sim.step(1)
    assert app.sim.legacy.output['fan_command']==before+5


def test_failed_enable_and_reload_return_http_error(app):
    import http.client
    import threading
    directory=app.plugins.plugins.plugin_root/'broken-plugin';directory.mkdir(parents=True)
    (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id='broken-plugin',name='Broken',version='1.0.0',entry='entry.py')))
    (directory/'entry.py').write_text('def setup(host): raise RuntimeError("broken entry")\n')
    app.plugins.plugin_host.rescan()
    thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
    try:
        for action in ('enable','reload'):
            connection=http.client.HTTPConnection('127.0.0.1',app.server_port,timeout=10)
            connection.request('POST','/api/plugins/host/v1/'+action,json.dumps({'id':'broken-plugin'}),{'Content-Type':'application/json'})
            response=connection.getresponse();data=json.loads(response.read());connection.close()
            assert response.status==409
            assert 'broken entry' in data['error']
            assert not data['plugins'][0]['enabled']
    finally:app.shutdown();thread.join(5)


def test_compatibility_reports_host_version_and_rejects_typos(tmp_path):
    directory=tmp_path/'plugins'/'future-plugin';directory.mkdir(parents=True)
    manifest=dict(schema='gatecar.plugin.v1',id='future-plugin',name='Future',version='1.0.0',entry='entry.py',requires={'host':'>=2.0'})
    (directory/'gatecar-plugin.json').write_text(json.dumps(manifest))
    (directory/'entry.py').write_text('def setup(host): pass\n')
    host=PluginHost(directory.parent)
    try:assert any('>=2.0' in error for error in host.list()[0]['compatibility_errors'])
    finally:host.close()
    manifest['requires']={'engine':['front_steer']}
    (directory/'gatecar-plugin.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='未知字段'):normalize_import(directory)


def test_switch_notice_bad_format_and_failed_snapshot_keep_capabilities_consistent(app):
    directory=app.plugins.plugins.plugin_root/'steering-only';directory.mkdir(parents=True)
    (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id='steering-only',name='Steering',version='1.0.0',entry='entry.py',requires={'engines':['front_steer']})))
    (directory/'entry.py').write_text('def setup(host): host.provide("course.format:BAD FORMAT", lambda data:data)\n')
    app.plugins.plugin_host.rescan()
    app.sim.reset({'drive_model':'front_steer'})
    assert app.plugins.plugin_host.enable('steering-only')
    app.plugins._sync_plugin_formats()
    assert app.plugins.plugin_host.errors
    app.plugins.plugin_host._provides['filter:snapshot:bad']=lambda sim,value:[]
    app.sim.reset({'drive_model':'differential'})
    host=app.plugins.plugin_host
    assert host.provides()['engine:capabilities']['active_engine']==app.sim.drive_model
    assert '手动启用' in host.list()[0]['error']
    assert not json.loads(host.state_path.read_text())['steering-only']
    app.sim.reset({'drive_model':'front_steer'})
    assert not host.list()[0]['enabled']
    reopened=PluginHost(host.dir,capabilities={'engine:capabilities':{'active_engine':'front_steer'}})
    try:assert '手动启用' in reopened.list()[0]['error']
    finally:reopened.close()
    assert host.enable('steering-only')


def test_legacy_permission_metadata_is_warned_and_preserved(tmp_path):
    directory=tmp_path/'plugins'/'legacy-permissions';directory.mkdir(parents=True)
    (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id='legacy-permissions',name='Legacy',version='1.0.0',entry='entry.py',permissions=['storage','ui','log'])))
    (directory/'entry.py').write_text('def setup(host): host.provide("legacy-ok",True)\n')
    host=PluginHost(directory.parent)
    try:
        assert host.enable('legacy-permissions')
        assert host.provides()['legacy-ok']
        assert host.list()[0]['permission_warnings']
        assert normalize_import(directory)['plugin']['permissions']==['storage','ui','log']
    finally:host.close()


def test_market_index_serializes_vehicle_labels():
    from gatecar_plugins.plugin_market import validate_index
    data=validate_index(dict(schema='gatecar.market.v1',title='车型索引',plugins=[dict(
        id='steering-only',name='Steering',kind='code',engines=['front_steer'],versions=[dict(
            version='1.0.0',commit='a'*40,github_url='https://github.com/qq735/gatecar-simulator')])]))
    assert json.loads(json.dumps(data))['plugins'][0]['engines']==['front_steer']


def test_invalid_manifest_metadata_does_not_break_market_payload(tmp_path):
    directory=tmp_path/'plugins'/'invalid-metadata';directory.mkdir(parents=True)
    (directory/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v1',id='invalid-metadata',name='Invalid',version='1.0.0',entry='entry.py',requires={'engines':'differential'},permissions={'bad':True})))
    (directory/'entry.py').write_text('def setup(host): pass\n')
    host=PluginHost(directory.parent)
    try:
        row=json.loads(json.dumps(host.list()))[0]
        assert row['status']=='failed' and row['error']
        assert row['requires']=={} and row['permissions'] is None
    finally:host.close()


def test_controller_reset_exception_stops_instead_of_continuing_inconsistent_state(app):
    app.sim.reset({'drive_model':'front_steer'})
    app.sim.load_plugin(white_track())
    source=b'''calls=0
def reset(config):
 global calls
 calls+=1
 if calls>2: raise RuntimeError('reset failed deliberately')
 return {}
def step(sensors,state):
 return {'speed_m_s':.2,'steer_deg':0.,'enabled':True}
'''
    app.sim.import_python('controller.py',source)
    app.sim.step(4)
    before=app.sim.time
    with pytest.raises(RuntimeError):app.sim.reset()
    assert app.sim._status()=='stopped'
    assert app.sim.vl==app.sim.vr==0
    assert '复位失败' in app.sim.controller_error
    assert app.sim.step(10)['state']['time_s']==before
