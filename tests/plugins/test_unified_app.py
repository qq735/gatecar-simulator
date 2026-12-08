import json
from pathlib import Path
import shutil

import pytest

from threewheel.server import Server
from track import Track
from workspace_controller import workspace_template,find_compiler

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def app(tmp_path):
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'plugins',replay_dir=tmp_path/'replays') as app:
        yield app


def test_models_keep_geometry_and_shared_market_and_replay(app):
    plugin_runtime=app.plugins
    assert app.lock is plugin_runtime.lock
    for model in ('differential','front_steer','differential'):
        state=app.sim.reset({'drive_model':model,'mode':'demo'})
        assert state['drive_model']==model
        assert state['config']['wheelbase_m']==pytest.approx(.137 if model=='differential' else .2)
        assert state['config']['track_width_m']==pytest.approx(.155 if model=='differential' else .145)
        assert app.sim.step(4)['state']['time_s']==.02
        app.sim.stop()
        assert app.plugins is plugin_runtime
    runs=app.replays.list()
    assert len(runs)==3


def test_original_camera_noise_deadzone_seed_and_native_config_filter_take_effect(app):
    state=app.sim.reset({'drive_model':'front_steer','mode':'manual','manual_left_m_s':.1,
                         'manual_right_m_s':.1,'camera_noise':35,'motor_deadzone':.2,'seed':99})
    state=app.sim.step(4)
    assert state['state']['speed_m_s']==0
    assert len(set(state['camera_gray']))>2
    assert app.sim.legacy.cfg['seed']==99
    def settings(sim,value):
        value.update(noise_adc=73,gate_ampere_turns=31)
        return value
    app.plugins.plugin_host._provides['filter:config:verify']=settings
    app.sim.reset({'motor_deadzone':0})
    assert app.sim.legacy.cfg['noise_adc']==73
    assert app.sim.legacy.cfg['gate_ampere_turns']==31
    assert app.sim.step(4)['state']['speed_m_s']>0


def test_v1_plugin_command_reset_works_on_both_models(app):
    target=app.plugins.plugins.plugin_root/'appearance-kit'
    shutil.copytree(ROOT/'examples/plugins/appearance-kit',target)
    app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('appearance-kit')
    command=app.plugins.plugin_host.provides()['command:appearance-kit/reset']['callback']
    for model in ('differential','front_steer'):
        app.sim.reset({'drive_model':model});app.sim.step(4)
        state=command(app.plugins.adapter.view(app.sim),None)
        assert state['t']==0
        assert app.sim.drive_model==model


@pytest.mark.skipif(not find_compiler(),reason='C compiler unavailable')
def test_shared_c_workspace_drives_both_kernels_and_failed_build_keeps_controller(app):
    files=workspace_template()
    for model in ('differential','front_steer'):
        app.sim.reset({'drive_model':model,'mode':'demo'})
        result=app.sim.run_workspace(files,{})
        assert result['state']['config']['mode']=='user_code'
        state=app.sim.step(40)
        assert state['error']==''
        assert state['state']['speed_m_s']>0
        with pytest.raises(ValueError):app.sim.run_workspace({'broken.c':'syntax error'}, {})
        assert app.sim.step(4)['state']['speed_m_s']>0


def test_plugin_state_is_persisted_without_changing_v1_manifest(app,tmp_path):
    manifest={'schema':'gatecar.plugin.v1','id':'state-demo','name':'State demo','version':'1.0.0','entry':'plugin.py'}
    source=tmp_path/'source';source.mkdir()
    (source/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf8')
    (source/'plugin.py').write_text('def setup(host):\n host.command("model","车型",lambda sim,args:sim.drive_model)\n',encoding='utf8')
    app.plugins.plugins.install(source);app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('state-demo')
    callback=app.plugins.plugin_host.provides()['command:state-demo/model']['callback']
    for model in ('differential','front_steer'):
        app.sim.reset({'drive_model':model})
        assert callback(app.plugins.adapter.view(app.sim),None)==model
    assert json.loads((app.plugins.plugins.plugin_root/'state-demo/gatecar-plugin.json').read_text())==manifest

    from gatecar_plugins.plugin_host import PluginHost
    app.plugins.plugin_host.close()
    reopened=PluginHost(app.plugins.plugins.plugin_root)
    try:assert reopened.list()[0]['enabled']
    finally:reopened.close()
