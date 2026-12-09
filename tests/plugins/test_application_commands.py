import json
from pathlib import Path

import pytest

from gatecar_plugins.application_commands import Commands
from gatecar_plugins.assembly import Application
from gatecar_plugins.services import FileStore, MemoryStore, Telemetry

ROOT = Path(__file__).resolve().parents[2]


def config(name='headless-minimal.json'):
    return json.loads((ROOT/'examples'/name).read_text(encoding='utf-8'))


def commands(app, storage=None):
    return Commands(app.kernel.root.get('simulation.session'), app.kernel.root.get('simulation.scheduler'),
                    Telemetry(), storage or MemoryStore(), scope=app.kernel.root)


def test_reconfigure_run_and_replay_survive_document_store_restart(tmp_path):
    store = FileStore(tmp_path/'documents')
    with Application(config(), ROOT/'examples') as app:
        api = commands(app, store)
        result = api.execute('configure', {'scene':{'boundary_m':.2}})
        assert result['tick'] == 0
        api.execute('run', {'ticks':20,'command':{'speed_m_s':1}})
        replay = api.execute('replay', {'action':'save','title':'A real run'})
        assert [frame['time_s'] for frame in replay['frames']] == [0.,.05,.1]
        assert replay['result']['tick'] == 20
        assert replay['project']['scene']['boundary_m'] == .2
        assert api.replays()['runs'][0]['id'] == replay['id']
        assert api.execute('replay', {'action':'get','id':replay['id']}) == replay
        api.execute('project', {'action':'save','key':'project-example'})
        assert api.execute('project', {'key':'project-example'})['engine'] == 'engine.minimal'
    reopened = FileStore(tmp_path/'documents')
    assert reopened.get('replay-'+replay['id'])['result']['tick'] == 20
    assert reopened.get('project-current')['scene']['boundary_m'] == .2


def test_catalog_and_configuration_switch_preloaded_engine():
    value = config('headless-differential.json')
    value['plugins'] += ['plugins/engine-steering']
    with Application(value, ROOT/'examples') as app:
        api = commands(app)
        assert {row['service'] for row in api.catalog()['engines']} == {'engine.differential','engine.steering'}
        assert api.catalog()['engine'] == 'engine.differential'
        assert api.track()['route']['points']
        api.execute('configure', {'engine':'engine.steering','config':{'mode':'demo'}})
        result = api.execute('run', {'ticks':4})
        assert result['time_s'] == .02
        assert result['engine']['drive_model'] == 'front_steer'
        assert api.catalog()['engine'] == 'engine.steering'


def test_imported_controller_runs_and_failed_candidate_preserves_process():
    value = config('headless-differential.json')
    source = '''def reset(config):
    return {}
def step(sensors,state):
    return {'left_speed_m_s':.2,'right_speed_m_s':.2,'enabled':True,'fan':0}
'''
    process = None
    with Application(value, ROOT/'examples') as app:
        api = commands(app)
        api.execute('load_controller', {'language':'python','source':source})
        process = api.session._engine.sim.differential.controller.process
        assert process.is_alive()
        result = api.execute('run', {'ticks':4})
        assert result['engine']['state']['speed_m_s'] > 0
        with pytest.raises(SyntaxError):
            api.execute('load_controller', {'source':'def step(: syntax'})
        assert process.is_alive()
        assert api.execute('step')['tick'] == 5
    assert process is not None and not process.is_alive()


def test_argument_errors_do_not_mutate_session_or_create_replays():
    with Application(config(), ROOT/'examples') as app:
        api = commands(app)
        before = api.session.snapshot()
        for command, args in [('load_controller', {'language':'unknown'}),
                              ('load_controller', {'language':'workspace','files':'bad'}),
                              ('replay', {'action':'get','id':'../escape'}),
                              ('replay', {'title':''}), ('run',[]), ('unknown',{})]:
            with pytest.raises(ValueError):
                api.execute(command, args)
        assert api.session.snapshot() == before
        assert api.replays() == {'runs':[]}
        with pytest.raises(ValueError):
            api.execute('configure', {'scene':{'boundary_m':0}})
        assert api.session.snapshot() == before
        assert api.catalog()['selected'] == {}
        with pytest.raises(ValueError):
            api.execute('configure', {'services':{'controller':{'service':'missing.controller'}}})
        assert api.catalog()['selected'] == {}
        assert api.execute('replays', {'action':'list'}) == {'runs':[]}


def test_market_sources_use_replaceable_store(tmp_path):
    from gatecar_plugins.builtin_services import Distribution
    store = FileStore(tmp_path/'documents')
    market = Distribution(store, tmp_path/'installed')
    with Application(config(), ROOT/'examples') as app:
        api = Commands(app.kernel.root.get('simulation.session'),app.kernel.root.get('simulation.scheduler'),
                       Telemetry(),store,scope=app.kernel.root,market=market)
        assert api.execute('market', {'sources':['local-test']}) == {'sources':['local-test']}
        assert Distribution(FileStore(tmp_path/'documents'), tmp_path/'installed').sources() == ['local-test']
        with pytest.raises(RuntimeError, match='unavailable'):
            api.execute('updates', {'action':'check'})
