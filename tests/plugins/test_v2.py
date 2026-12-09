import http.client
import json
from pathlib import Path
import shutil
import threading

import pytest

from gatecar_plugins.scenario_plugins import normalize_import
from threewheel.server import Server
from track import Track

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def app(tmp_path):
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                plugin_dir=tmp_path/'plugins',replay_dir=tmp_path/'replays') as server:
        yield server


def package(path,identifier,*,provides=None,inject=None,source='def setup(ctx): pass\n'):
    path.mkdir(parents=True)
    raw=dict(schema='gatecar.plugin.v2',id=identifier,name=identifier,version='1.0.0',entry='entry.py',
             provides=provides or [],inject=inject or [])
    (path/'gatecar-plugin.json').write_text(json.dumps(raw),encoding='utf-8')
    (path/'entry.py').write_text(source,encoding='utf-8')
    return path


def test_installed_v2_dependencies_reload_and_v1_compatibility(app,tmp_path):
    source=package(tmp_path/'source','v2-store',provides=[dict(name='demo.store',version='1.0.0')],
                   source='def setup(ctx): ctx.provide("demo.store", {"value":1})\n')
    consumer=package(tmp_path/'reader','v2-reader',provides=[dict(name='demo.reader',version='1.0.0')],
                     inject=[dict(name='demo.store',version='>=1.0.0'),dict(name='legacy.catalog',version='>=1.0.0')],
                     source='def setup(ctx):\n store=ctx.require("demo.store")\n ctx.provide("demo.reader",lambda:store["value"])\n ctx.log("reader loaded")\n')
    for path in (source,consumer):
        assert normalize_import(path)['plugin']['schema']=='gatecar.plugin.v2'
        app.plugins.plugins.install(path)
    shutil.copytree(ROOT/'examples/plugins/appearance-kit',app.plugins.plugins.plugin_root/'appearance-kit')
    host=app.plugins.plugin_host;host.rescan()
    assert host.enable('appearance-kit')
    assert host.enable_all()=={'appearance-kit':True,'v2-reader':True,'v2-store':True}
    assert app.plugins.kernel.root.get('demo.reader')()==1
    assert host.provides()['command:appearance-kit/reset']
    assert any(row['message']=='reader loaded' for row in host.logs)
    host.disable('v2-store')
    assert next(row for row in host.list() if row['id']=='v2-reader')['status']=='waiting'
    installed=app.plugins.plugins.plugin_root/'v2-store'/'entry.py'
    installed.write_text('def setup(ctx): ctx.provide("demo.store", {"value":2})\n',encoding='utf-8')
    assert host.reload('v2-store')
    assert app.plugins.kernel.root.get('demo.reader')()==2
    installed.write_text('def setup(ctx): raise RuntimeError("broken replacement")\n',encoding='utf-8')
    assert not host.reload('v2-store')
    assert next(row for row in host.list() if row['id']=='v2-reader')['status']=='waiting'
    assert json.loads(host.v2.state_path.read_text())['v2-reader'] is True
    installed.write_text('def setup(ctx): ctx.provide("demo.store", {"value":3})\n',encoding='utf-8')
    assert host.reload('v2-store')
    assert app.plugins.kernel.root.get('demo.reader')()==3
    for model in ('differential','front_steer'):
        app.sim.reset({'drive_model':model})
        assert app.sim.step(4)['state']['time_s']==.02


def test_missing_dependency_does_not_import_entry(app,tmp_path):
    marker=tmp_path/'must-not-exist'
    source=package(tmp_path/'source','v2-reader',inject=[dict(name='missing',version='>=1.0.0')],
                   source=f'from pathlib import Path\nPath({str(marker)!r}).touch()\ndef setup(ctx): pass\n')
    app.plugins.plugins.install(source);app.plugins.plugin_host.rescan()
    assert not app.plugins.plugin_host.enable('v2-reader')
    assert not marker.exists()
    assert 'missing' in next(row for row in app.plugins.plugin_host.list() if row['id']=='v2-reader')['error']


def test_v2_restart_state_and_diagnostic_http(app,tmp_path):
    source=package(tmp_path/'source','v2-store',provides=[dict(name='demo.store',version='1.0.0')],
                   source='def setup(ctx): ctx.provide("demo.store", {"secret":"non-exportable"})\n')
    app.plugins.plugins.install(source);app.plugins.plugin_host.rescan()
    assert app.plugins.plugin_host.enable('v2-store')
    assert json.loads((app.plugins.plugins.plugin_root.parent/'plugins-v2-state.json').read_text())=={'v2-store':True}
    from gatecar_plugins.runtime import PluginRuntime
    from integrations.unified import UnifiedAdapter
    app.plugins.close()
    runtime=PluginRuntime(UnifiedAdapter(lambda handler:app.sim),app.plugins.data_root,app.lock)
    app.plugins=runtime;app.sim.runtime=runtime
    assert runtime.kernel.root.get('demo.store')=={'secret':'non-exportable'}
    thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
    try:
        connection=http.client.HTTPConnection('127.0.0.1',app.server_port,timeout=10)
        connection.request('GET','/api/plugin-kernel')
        response=connection.getresponse();data=json.loads(response.read());connection.close()
        assert response.status==200
        services=[p for s in data['scopes'] for p in s['plugins']]
        assert any(p['id']=='v2-store' and p['state']=='active' for p in services)
        assert 'non-exportable' not in json.dumps(data)
    finally:app.shutdown();thread.join(5)


def test_malformed_v2_library_metadata_is_a_warning_not_startup_failure(tmp_path):
    from gatecar_plugins.scenario_plugins import PluginLibrary
    raw=dict(schema='gatecar.plugin.v2',id='v2-store',name='Store',version='1.0.0',entry='entry.py')
    path=tmp_path/'library.json'
    path.write_text(json.dumps([dict(schema='gatecar.scenario.v1',id='v2-store',name=123,kind='code',plugin=raw)]))
    library=PluginLibrary(path,tmp_path/'plugins')
    assert library.warning and path.exists()
    with pytest.raises(ValueError):normalize_import(dict(schema='gatecar.plugin.v2',id='v2-store',name='Bad',kind='code',plugin=raw))


def test_v2_http_update_failure_restores_previous_active_package(app,tmp_path,monkeypatch):
    source=package(tmp_path/'source','v2-store',provides=[dict(name='demo.store',version='1.0.0')],
                   source='def setup(ctx): ctx.provide("demo.store", 1)\n')
    thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
    def request(path,data):
        connection=http.client.HTTPConnection('127.0.0.1',app.server_port,timeout=10)
        connection.request('POST',path,json.dumps(data),{'Content-Type':'application/json'})
        response=connection.getresponse();status=response.status;body=json.loads(response.read());connection.close()
        return status,body
    try:
        _,checked=request('/api/plugin-assistant/v1/local',{'path':str(source)})
        assert request('/api/plugin-assistant/v1/confirm',{'confirmation':checked['confirmation']})[0]==201
        assert request('/api/plugins/host/v1/enable',{'id':'v2-store'})[0]==200
        manifest=json.loads((source/'gatecar-plugin.json').read_text());manifest['version']='2.0.0'
        (source/'gatecar-plugin.json').write_text(json.dumps(manifest))
        (source/'entry.py').write_text('def setup(ctx): ctx.provide("demo.store", 2)\n')
        _,checked=request('/api/plugin-assistant/v1/local',{'path':str(source)})
        with monkeypatch.context() as change:
            def fail(value):raise OSError('metadata disk failure')
            change.setattr(app.plugins.market,'save',fail)
            assert request('/api/plugin-assistant/v1/confirm',{'confirmation':checked['confirmation']})[0]>=400
        assert app.plugins.kernel.root.get('demo.store')==1
        _,checked=request('/api/plugin-assistant/v1/local',{'path':str(source)})
        assert request('/api/plugin-assistant/v1/confirm',{'confirmation':checked['confirmation']})[0]==201
        assert request('/api/plugins/host/v1/enable',{'id':'v2-store'})[0]==200
        assert app.plugins.kernel.root.get('demo.store')==2
    finally:app.shutdown();thread.join(5)


def test_waiting_consumer_survives_restart_and_recovers_after_provider_enable(app,tmp_path):
    for identifier,services,deps,source in [
        ('v2-store',[dict(name='store',version='1.0.0')],[], 'def setup(ctx): ctx.provide("store",1)\n'),
        ('v2-reader',[dict(name='reader',version='1.0.0')],[dict(name='store',version='>=1.0.0')],
         'def setup(ctx): ctx.provide("reader",ctx.require("store")+1)\n')]:
        app.plugins.plugins.install(package(tmp_path/identifier,identifier,provides=services,inject=deps,source=source))
    host=app.plugins.plugin_host;host.rescan()
    assert all(host.enable_all().values())
    host.disable('v2-store')
    app.plugins.close()
    from gatecar_plugins.runtime import PluginRuntime
    from integrations.unified import UnifiedAdapter
    runtime=PluginRuntime(UnifiedAdapter(lambda handler:app.sim),app.plugins.data_root,app.lock)
    app.plugins=runtime;app.sim.runtime=runtime
    assert next(row for row in runtime.plugin_host.list() if row['id']=='v2-reader')['status']=='waiting'
    assert json.loads(runtime.plugin_host.v2.state_path.read_text())['v2-reader']
    assert runtime.plugin_host.enable('v2-store')
    assert runtime.kernel.root.get('reader')==2


@pytest.mark.parametrize('exception',['SystemExit','GeneratorExit'])
def test_entry_exit_is_a_failed_plugin_not_an_exited_host(app,tmp_path,exception):
    source=package(tmp_path/'source','v2-exit',source=f'def setup(ctx): raise {exception}("entry exited")\n')
    app.plugins.plugins.install(source);app.plugins.plugin_host.rescan()
    assert not app.plugins.plugin_host.enable('v2-exit')
    assert 'entry exited' in next(row for row in app.plugins.plugin_host.list() if row['id']=='v2-exit')['error']
    assert app.sim.step(4)['state']['time_s']==.02


def test_state_write_failure_is_visible_without_false_activation_failure(app,tmp_path):
    source=package(tmp_path/'source','v2-store',provides=[dict(name='store',version='1.0.0')],
                   source='def setup(ctx): ctx.provide("store",1)\n')
    app.plugins.plugins.install(source);app.plugins.plugin_host.rescan()
    blocker=tmp_path/'not-a-directory';blocker.write_text('blocked')
    app.plugins.plugin_host.v2.state_path=blocker/'state.json'
    assert app.plugins.plugin_host.enable('v2-store')
    assert app.plugins.kernel.root.get('store')==1
    assert next(row for row in app.plugins.plugin_host.list() if row['id']=='v2-store')['persistence_warning']
    assert any('could not be saved' in row['error'] for row in app.plugins.plugin_host.errors)
