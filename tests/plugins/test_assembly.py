import json
from pathlib import Path
import subprocess
import sys

import pytest

from gatecar_plugins.assembly import load
from gatecar_plugins.session import Session, BatchScheduler
from gatecar_plugins.simulation_contracts import EngineDefinition

ROOT = Path(__file__).resolve().parents[2]


def test_config_runs_without_application_imports_and_closes():
    code = '''
import sys
from gatecar_plugins.assembly import load
with load('examples/headless-minimal.json') as app:
    result = app.run()
    assert result['tick'] == 20 and result['time_s'] == .1
    assert abs(result['engine']['x_m']-.1) < 1e-12
assert not app.kernel.root.active
assert not any(x in sys.modules for x in ('gatecar_plugins.runtime','http.server','simulation','threewheel.server','numpy','scipy','shapely'))
'''
    subprocess.run([sys.executable, '-S', '-c', code], cwd=ROOT, check=True, capture_output=True)


def test_headless_cli_emits_utf8_under_windows_legacy_console_encoding():
    import os
    result = subprocess.run([sys.executable,'-m','gatecar_plugins.assembly','examples/headless-differential.json'],
        cwd=ROOT,env={**os.environ,'PYTHONIOENCODING':'gbk'},capture_output=True,check=True)
    state = json.loads(result.stdout.decode('utf-8'))
    assert state['tick'] == 20 and state['time_s'] == .1
    assert state['engine']['demonstration_warning']


def test_serve_entry_accepts_custom_host_without_http_or_desktop(tmp_path):
    package = tmp_path/'host'
    package.mkdir()
    (package/'gatecar-plugin.json').write_text(json.dumps(dict(
        schema='gatecar.plugin.v2',id='custom-host',name='Custom host',version='1.0.0',entry='entry.py',
        provides=[dict(name='application.host',version='1.0.0')],inject=[])))
    (package/'entry.py').write_text('''from pathlib import Path
ROOT=Path(__file__).parent
class Host:
    def run(self): (ROOT/'ran.txt').write_text('ran')
    def close(self): (ROOT/'closed.txt').write_text('closed')
def setup(ctx):
    value=Host()
    ctx.cleanup(value.close)
    ctx.provide('application.host',value)
''')
    config=json.loads((ROOT/'examples/headless-minimal.json').read_text())
    config['plugins']=[str(ROOT/'examples/plugins/engine-minimal'),'host']
    config['providers']['application.host']='custom-host'
    path=tmp_path/'app.json'
    path.write_text(json.dumps(config))
    subprocess.run([sys.executable,'-S','-m','gatecar_plugins.assembly',str(path),'--serve'],cwd=ROOT,capture_output=True,check=True)
    assert (package/'ran.txt').read_text()=='ran'
    assert (package/'closed.txt').read_text()=='closed'


def test_example_collision_and_detached_snapshot():
    with load(ROOT/'examples/headless-minimal.json') as app:
        session = app.kernel.root.get('simulation.session')
        result = app.kernel.root.get('simulation.scheduler').run(250, {'speed_m_s': 1})
        assert result['engine'] == {'x_m': 1., 'collision': True}
        result['engine']['x_m'] = 90
        assert session.snapshot()['engine']['x_m'] == 1.


def test_reject_step_before_mutation_and_failure_requires_reset():
    with load(ROOT/'examples/headless-minimal.json') as app:
        session = app.kernel.root.get('simulation.session')
        before = session.snapshot()
        for dt in (.01, float('nan'), True):
            with pytest.raises(ValueError):
                session.step(dt_s=dt)
            assert session.snapshot() == before
        with pytest.raises(ValueError):
            session.step({'speed_m_s': float('inf')})
        assert session.snapshot()['tick'] == 0
        assert session.state == 'error'
        with pytest.raises(RuntimeError):
            session.step()
        session.reset()
        assert session.step({'speed_m_s': 1})['engine']['x_m'] == .005


def test_failed_candidate_keeps_previous_engine_and_closes_resources(tmp_path):
    # Real candidate resources, not mocked cleanup counters.
    handles = []
    class Engine:
        def __init__(self):
            self.file = (tmp_path/f'{len(handles)}.txt').open('w')
            handles.append(self.file)
        def reset(self, config, scene):
            if config.get('fail'):
                raise ValueError('bad configuration')
            self.x = 0
        def sample(self, t): return {}
        def advance(self, dt, command): self.x += 1
        def snapshot(self): return {'x': self.x}
        def close(self): self.file.close()
    session = Session(EngineDefinition(Engine))
    try:
        session.reset()
        session.step()
        with pytest.raises(ValueError, match='bad configuration'):
            session.reset({'fail': True})
        assert handles[1].closed and not handles[0].closed
        assert session.snapshot()['engine'] == {'x': 1}
        assert session.snapshot()['state'] == 'paused'
        session.reset()
        assert handles[0].closed
    finally:
        session.close()
    assert all(h.closed for h in handles)
    session.close()
    with pytest.raises(RuntimeError, match='closed'):
        session.step()


def test_configuration_selects_replacement_engine_without_core_changes(tmp_path):
    package = tmp_path/'engine'
    package.mkdir()
    manifest = json.loads((ROOT/'examples/plugins/engine-minimal/gatecar-plugin.json').read_text())
    manifest['id'] = 'replacement-engine'
    manifest['provides'][0]['name'] = 'engine.replacement'
    (package/'gatecar-plugin.json').write_text(json.dumps(manifest))
    source = (ROOT/'examples/plugins/engine-minimal/entry.py').read_text().replace('engine.minimal', 'engine.replacement').replace('self.x = 0.', 'self.x = .2')
    (package/'entry.py').write_text(source)
    config = json.loads((ROOT/'examples/headless-minimal.json').read_text())
    config.update(plugins=['engine'], engine='engine.replacement', providers={})
    path = tmp_path/'app.json'
    path.write_text(json.dumps(config))
    with load(path) as app:
        assert app.run()['engine']['x_m'] == pytest.approx(.3)


def test_invalid_batch_count_never_advances():
    with load(ROOT/'examples/headless-minimal.json') as app:
        scheduler = app.kernel.root.get('simulation.scheduler')
        session = app.kernel.root.get('simulation.session')
        for ticks in (-1, True, 1.5):
            with pytest.raises(ValueError): scheduler.run(ticks)
        assert session.snapshot()['tick'] == 0


def test_failed_reset_does_not_unlock_failed_engine():
    with load(ROOT/'examples/headless-minimal.json') as app:
        session = app.kernel.root.get('simulation.session')
        with pytest.raises(ValueError): session.step({'speed_m_s': float('nan')})
        with pytest.raises(ValueError): session.reset(scene={'boundary_m': -1})
        assert session.state == 'error'
        with pytest.raises(RuntimeError): session.run()


def test_cleanup_failure_is_reported_and_can_be_retried():
    class Resource:
        def reset(self, config, scene): self.attempts = 0
        def sample(self, t): return {}
        def advance(self, dt, cmd): pass
        def snapshot(self): return {}
        def close(self):
            self.attempts += 1
            if self.attempts == 1: raise OSError('retry close')
    session = Session(EngineDefinition(Resource))
    session.reset()
    with pytest.raises(RuntimeError,match='cleanup incomplete'): session.close()
    session.close()
    assert session.cleanup_errors == ['retry close']


def test_engine_error_remains_readable_when_engine_snapshot_breaks():
    class Engine:
        def reset(self,config,scene): self.valid = True
        def sample(self,t): return {}
        def advance(self,dt,command):
            self.valid = False
            raise ValueError('advance failed')
        def snapshot(self):
            if not self.valid: raise ValueError('snapshot failed')
            return {'ready':True}
        def close(self): pass
    session = Session(EngineDefinition(Engine))
    try:
        session.reset()
        with pytest.raises(ValueError,match='advance failed'): session.step()
        state = session.snapshot()
        assert state['error'] == 'advance failed'
        assert state['engine_error'] == 'snapshot failed'
        assert state['tick'] == 0
    finally: session.close()


def test_two_schedulers_cannot_advance_one_session_concurrently():
    import threading
    entered, release = threading.Event(), threading.Event()
    class Engine:
        def reset(self,config,scene): self.steps = 0
        def sample(self,t):
            entered.set()
            assert release.wait(5)
            return {}
        def advance(self,dt,command): self.steps += 1
        def snapshot(self): return {'steps':self.steps}
        def close(self): pass
    session = Session(EngineDefinition(Engine))
    session.reset()
    first, second = BatchScheduler(session), BatchScheduler(session)
    results = []
    worker = threading.Thread(target=lambda:results.append(first.run(1)))
    worker.start()
    assert entered.wait(5)
    # Release sample via a timer while the second driver waits for the session
    # lock. The active claim remains held until first completes its snapshot.
    release.set()
    try:
        try: other = second.run(1)
        except RuntimeError: other = None
        worker.join(5)
        assert not worker.is_alive()
        assert results[0]['tick'] == 1
        assert session.tick in (1,2)
    finally:
        release.set(); worker.join(5)
        first.close(); second.close(); session.close()
