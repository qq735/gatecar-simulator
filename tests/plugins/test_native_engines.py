import json
from pathlib import Path

import pytest

from gatecar_plugins.engines.native import DifferentialEngine, SteeringEngine
from gatecar_plugins.engines.legacy_app import UnifiedSimulator
from track import Track

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('engine_type,model', [(DifferentialEngine,'differential'), (SteeringEngine,'front_steer')])
@pytest.mark.parametrize('mode', ['demo','manual'])
def test_split_native_engine_matches_legacy_cycle(engine_type, model, mode):
    config = dict(mode=mode, manual_left_m_s=.3, manual_right_m_s=.4,
                  camera_noise=7, gyro_noise_deg_s=2, seed=93)
    legacy = UnifiedSimulator(Track(ROOT/'threewheel/data/course.json'))
    engine = engine_type()
    try:
        legacy.reset({**config, 'drive_model':model})
        engine.reset(config, {})
        for tick in range(12):
            samples = engine.sample(tick*.005)
            # Re-reading the same cycle cannot acquire another sample/random draw.
            assert engine.sample(tick*.005) == samples
            command = engine.control(samples)
            json.dumps(samples, allow_nan=False)
            json.dumps(command, allow_nan=False)
            engine.advance(.005, command)
            expected = legacy.step(1)
            actual = engine.snapshot()
            assert actual['state'] == expected['state']
            assert actual['camera_gray'] == expected['camera_gray']
            assert actual['status'] == expected['status']
            assert actual['trace'] == expected['trace']
    finally:
        engine.close()
        legacy.close()


@pytest.mark.parametrize('engine_type', [DifferentialEngine, SteeringEngine])
def test_native_step_rejects_wrong_timestep_and_cleans_after_failed_reset(engine_type):
    engine = engine_type()
    try:
        engine.reset({'mode':'demo'}, {})
        samples = engine.sample(0.)
        before = engine.snapshot()
        with pytest.raises(ValueError, match='5 ms'):
            engine.advance(.01, engine.control(samples))
        assert engine.snapshot() == before
        with pytest.raises(ValueError):
            engine.reset({'unknown_parameter':1}, {})
        assert engine.snapshot() == before
        engine.advance(.005, engine.control(samples))
        assert engine.snapshot()['state']['time_s'] == .005
    finally:
        engine.close()
    engine.close()


def test_generic_compatibility_facade_accepts_third_implementation():
    from integrations.unified import UnifiedSimulator as Facade
    class OtherImplementation:
        def __init__(self, track, replays):
            self.config = {'implementation':'other'}
            self.track = track
        def snapshot(self):
            return dict(self.config)
    implementation = Facade('scene', factory=OtherImplementation)
    assert implementation.track == 'scene'
    assert implementation.snapshot() == {'implementation':'other'}
    implementation.config = {'implementation':'replacement'}
    assert implementation.snapshot()['implementation'] == 'replacement'


@pytest.mark.parametrize('engine_type', [DifferentialEngine, SteeringEngine])
def test_native_engine_binds_existing_v2_processors_and_controller(engine_type):
    from gatecar_kernel import Kernel
    from gatecar_plugins.assembly import package_plugin
    kernel = Kernel()
    engine = engine_type()
    try:
        packages = [package_plugin(ROOT/'examples/plugins'/name) for name in ('gyro-noise','controller-shared')]
        for package in packages:
            kernel.root.register(package)
        kernel.root.enable(*(p.id for p in packages))
        engine.reset({'mode':'demo'}, {})
        engine.bind_services(kernel.root, {
            'processors':[{'service':'sensor.gyro-noise','parameters':{}}],
            'controller':{'service':'controller.shared','parameters':{'gain':0,'speed_m_s':.2}},
        })
        for tick in range(4):
            samples = engine.sample(tick*.005)
            engine.advance(.005, engine.control(samples))
        state = engine.snapshot()
        assert state['state']['time_s'] == .02
        assert state['state']['speed_m_s'] > 0
        assert engine._runtime.sensors.session.samples()['gyro']['sample_id'] == 3
        process = engine._runtime.controllers.current.controller.worker.process
    finally:
        engine.close()
        kernel.close()
    assert not process.is_alive()


def test_engine_steps_normalize_iterables_and_reject_overflow():
    from gatecar_plugins.simulation_contracts import EngineDefinition, timestep
    definition = EngineDefinition(lambda:None, (value for value in (.005,)))
    assert definition.steps_s == (.005,)
    assert timestep(.005, definition) == .005
    for value in (10**10000, float('nan'), True, -.005):
        with pytest.raises(ValueError):
            EngineDefinition(lambda:None, (value,))
        with pytest.raises(ValueError):
            timestep(value, definition)


def test_device_source_replaces_native_channel_and_releases_file(tmp_path):
    from gatecar_kernel import Kernel, Plugin, Service
    handles = []
    class Device:
        def __init__(self, context):
            self.file = (tmp_path/'device.txt').open('w')
            handles.append(self.file)
        def sample(self, now_s, samples):
            return {**samples, 'gyro_z_deg_s': 123., 'device_sample_time_s':now_s}
        def close(self):
            self.file.close()
    def setup(ctx):
        ctx.provide('sensor.device.test', dict(schema='gatecar.sensor.device.v1',name='Replacement gyro',parameters={},create=Device))
    kernel = Kernel()
    kernel.root.register(Plugin('device-test',setup,provides=(Service('sensor.device.test'),)))
    kernel.root.enable('device-test')
    engine = DifferentialEngine()
    try:
        engine.reset({'mode':'manual'}, {})
        engine.bind_services(kernel.root, {'devices':[{'service':'sensor.device.test'}]})
        samples = engine.sample(0.)
        assert samples['gyro_z_deg_s'] == 123.
        assert samples['device_sample_time_s'] == 0.
        assert len(handles) == 1 and not handles[0].closed
    finally:
        engine.close()
        kernel.close()
    assert handles[0].closed


def test_selected_native_provider_ignores_stale_legacy_model_field():
    engine = SteeringEngine()
    try:
        engine.reset({'drive_model':'differential','mode':'demo'}, {})
        assert engine.snapshot()['drive_model'] == 'front_steer'
        inputs = engine.sample(0.)
        engine.advance(.005,engine.control(inputs))
        assert engine.clock_tick() == 1
        engine.invalidate_sample()
        assert engine.sample(.005)['frame_new'] == 0
    finally:
        engine.close()
