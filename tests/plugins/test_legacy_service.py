import json
from pathlib import Path

import pytest

from gatecar_plugins.assembly import Application
from gatecar_plugins.legacy_service import LegacyService
from gatecar_plugins.ui import UIHost

ROOT = Path(__file__).resolve().parents[2]


def legacy_package(root):
    package = root/'plugins'/'legacy-example'
    package.mkdir(parents=True)
    manifest = dict(schema='gatecar.plugin.v1',id='legacy-example',name='Legacy fixture',version='1.0.0',entry='entry.py',
                    requires={'engines':['differential'],'capabilities':['track']},
                    permissions=['filter','events','command','panel','theme'])
    (package/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
    (package/'panel.html').write_text('<!doctype html><h1>Legacy panel</h1>',encoding='utf-8')
    (package/'entry.py').write_text('''from pathlib import Path
def setup(host):
    file=(Path(host.root)/'live.txt').open('w')
    def cleanup():
        file.close()
        (Path(host.root)/'closed.txt').write_text('closed')
    host.cleanup(cleanup)
    def configure(sim,value):
        value.update(mode='manual',manual_left_m_s=.3,manual_right_m_s=.3)
        return value
    host.filter('config',configure)
    host.on('after_step',lambda sim:sim.events.append({'event':'legacy after step','t':sim.time}))
    host.command('reset','Reset',lambda sim,args:sim.reset())
    host.panel('sample','Legacy panel','panel.html')
    host.theme('night','Night',{'--bg':'#123456'})
''',encoding='utf-8')
    (root/'plugins-state.json').write_text(json.dumps({'legacy-example':True}),encoding='utf-8')
    return package


def test_previously_enabled_v1_restores_only_after_engine_binding(tmp_path):
    installed = tmp_path/'installed'
    package = legacy_package(installed)
    value = json.loads((ROOT/'examples/headless-differential.json').read_text(encoding='utf-8'))
    value['builtins'] = ['legacy.host']
    value['parameters'] = {'legacy.host':{'root':str(installed)}}
    with Application(value, ROOT/'examples') as app:
        legacy = app.kernel.root.get('legacy.host')
        session = app.kernel.root.get('simulation.session')
        assert legacy.list()[0]['enabled']
        assert session.snapshot()['engine']['config']['mode'] == 'manual'
        assert session.snapshot()['engine']['config']['manual_left_m_s'] == .3
        app.run()
        assert session.snapshot()['engine']['state']['speed_m_s'] > 0
        assert any(row['event'] == 'legacy after step' for row in session._engine.sim.events)
        assert legacy.state(session)['t'] == session.snapshot()['time_s']
        proxy = legacy.provides()['app']
        assert proxy.get_sim(None) is session._engine.sim
        session.reconfigure(config={'seed':22})
        assert proxy.get_sim(None) is session._engine.sim
        active = session._engine.sim
        with pytest.raises(ValueError):
            session.reconfigure(selection={'devices':[{'service':'sensor.device.missing'}]})
        assert proxy.get_sim(None) is active
        body, csp = legacy.panel('legacy-example/sample')
        assert b'Legacy panel' in body and 'sandbox allow-scripts' in csp
        assert "default-src 'none'" in csp
        ui = UIHost(legacy=legacy)
        try:
            catalog = ui.catalog()
            assert any(row['descriptor']['legacy'] for row in catalog['contributions'])
        finally:
            ui.close()
        legacy.command('legacy-example/reset',{},session)
        assert session.snapshot()['tick'] == 0
        assert session.snapshot()['engine']['state']['time_s'] == 0
        assert legacy.disable('legacy-example')
        assert (package/'closed.txt').read_text() == 'closed'
        with pytest.raises(FileNotFoundError):
            legacy.panel('legacy-example/sample')
    assert not app.kernel.root.active


def test_unbound_legacy_host_does_not_execute_saved_plugin(tmp_path):
    installed = tmp_path/'installed'
    package = legacy_package(installed)
    host = LegacyService(installed/'plugins')
    try:
        assert host.list() == [] and host.provides() == {}
        assert not (package/'live.txt').exists()
        with pytest.raises(RuntimeError,match='Bind'):
            host.enable('legacy-example')
    finally:
        host.close()
    assert not (package/'live.txt').exists()


@pytest.mark.parametrize('method', ['panel','asset'])
def test_missing_legacy_assets_use_not_found_error(tmp_path, method):
    host = LegacyService(tmp_path)
    try:
        with pytest.raises(FileNotFoundError):
            getattr(host,method)('missing/item')
    finally:
        host.close()
