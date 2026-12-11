"""Official native engines behind the versioned sample/control/advance boundary.

Legacy UI compatibility lives in legacy_app, not in the application facade.
Each installed package binds one model; a consumer never dispatches on model IDs.
"""
from .._data_copy import deepcopy
import base64
import math
from pathlib import Path
import sys

from gatecar_plugins.simulation_contracts import EngineDefinition


_JSON_SCALARS = frozenset((type(None), bool, int, float, str))


def json_value(value):
    if type(value) in _JSON_SCALARS:
        return value
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, bytes)):
        return [json_value(item) for item in value]
    if hasattr(value, 'item'):
        return value.item()
    return value


class NativeEngine:
    model = None
    capabilities = {}

    def __init__(self, replay_store=None):
        self.replay_store = replay_store
        self.controller_diagnostics = ''
        self.sim = None
        self._pending = None
        self._runtime = None
        self._devices = None
        self._retired = []

    def get_capabilities(self):
        return deepcopy(self.capabilities)

    def describe_scene(self):
        if self.sim is None:
            raise RuntimeError('Reset engine before reading scene')
        return json_value(self.sim.track.payload())

    def activate(self):
        if self._runtime is not None and self._runtime.legacy is not None:
            self._runtime.legacy.activate(self._runtime.adapter.capabilities,self._runtime.adapter)

    def clock_tick(self):
        if self.sim is None:
            raise RuntimeError('Reset engine before reading clock')
        return self.sim.kernel.tick

    def invalidate_sample(self):
        self._pending = None

    def reset(self, config, scene):
        config = deepcopy(config)
        scene = deepcopy(scene)
        # Native sources currently use historical top-level imports. Keep this
        # compatibility local to the installed official implementation.
        root = Path(__file__).resolve().parents[2]
        native_path = str(root/'threewheel')
        if native_path not in sys.path:
            sys.path.insert(0, native_path)
        from track import Track
        from .legacy_app import UnifiedSimulator
        source = config.pop('python_source', None)
        workspace = config.pop('workspace_files', None)
        imported = config.pop('controller_import', None)
        if sum(value is not None for value in (source,workspace,imported)) > 1:
            raise ValueError('Select one controller source')
        # A saved legacy UI config can contain the previous model ID. Provider
        # selection is authoritative; the compatibility field is not a second
        # engine selector inside the native implementation.
        config.pop('drive_model', None)
        candidate = UnifiedSimulator(Track(root/'threewheel/data/course.json'),self.replay_store)
        diagnostics=''
        try:
            if scene:
                candidate._selected_data = scene.get('data', scene)
                candidate._selected_track = scene.get('id','configured-scene')
            requested_mode = config.get('mode', 'demo')
            candidate.reset({**config, 'drive_model': self.model,
                             'mode': 'demo' if any(value is not None for value in (source,workspace,imported)) else requested_mode})
            if source is not None:
                candidate.import_python('controller.py', source.encode('utf-8'))
            if workspace is not None:
                diagnostics=candidate.run_workspace(workspace, {}).get('diagnostics','')
            if imported is not None:
                if not isinstance(imported,dict) or set(imported)!={'filename','base64'}:
                    raise ValueError('Invalid imported controller')
                candidate.import_python(imported['filename'],base64.b64decode(imported['base64'],validate=True))
            if 'mode' in config and requested_mode!='user_code' and any(value is not None for value in (source,workspace,imported)):
                candidate.reset({'mode':requested_mode})
        except BaseException:
            candidate.close()
            raise
        old, self.sim = self.sim, candidate
        self.controller_diagnostics=diagnostics
        old_runtime, self._runtime = self._runtime, None
        old_devices, self._devices = self._devices, None
        self._pending = None
        self._retired.extend(resource for resource in (old_devices, old_runtime, old) if resource is not None)
        self._dispose_retired()

    def sample(self, now_s):
        if self.sim is None:
            raise RuntimeError('Reset engine before sampling')
        if not math.isclose(now_s, self.sim.time, abs_tol=1e-10):
            raise ValueError('Sample time differs from native engine clock')
        if self._pending is None:
            if self.sim.replay: self.sim.replay.start()
            self.sim._emit('before_step')
            acquired = self.sim.kernel.sample_cycle()
            self._pending = self.sample_inputs(acquired) if acquired is not None else None
            if self._pending is not None and self._devices is not None:
                self._pending = self._devices.sample(now_s, json_value(self._pending))
        return json_value(self._pending or {})

    def control(self, samples):
        if self._pending is None:
            raise RuntimeError('Sample engine before control')
        try:
            return json_value(self.sim.kernel.control_cycle(self.native_inputs(samples)))
        except Exception as error:
            self.sim.stop()
            self.sim.kernel.error = str(error)
            self.sim.kernel.controller_error = str(error)
            raise

    def native_inputs(self, samples):
        return deepcopy(samples)

    def sample_inputs(self, samples):
        return samples

    def bind_services(self, scope, selection):
        """Bind selected existing V2 scene/processor/controller services.

        Called on a fresh candidate after reset and before the session commits it.
        The session plugin declares dependencies on all selected service names.
        """
        from .pipeline import RuntimeBridge
        if self.sim is None:
            raise RuntimeError('Reset engine before binding services')
        if self._runtime is not None:
            raise RuntimeError('Reconstruct engine to replace service bindings')
        runtime = RuntimeBridge(scope, self.sim)
        self._runtime = runtime
        self.sim.runtime = runtime
        if runtime.legacy:
            # The first native reset happened before the V1 host had a model or
            # adapter. Rebuild now so restored config/camera/reset hooks apply.
            self.sim.reset()
        scene = selection.get('scene')
        if scene:
            runtime.scenes.select(self.sim, scene)
        processors = selection.get('processors', [])
        if processors:
            runtime.sensors.configure(self.sim, processors)
        controller = selection.get('controller')
        if controller:
            runtime.controllers.select(self.sim, controller['service'], controller.get('parameters', {}))
        if selection.get('devices'):
            from .devices import DeviceSources
            self._devices = DeviceSources()
            self._devices.configure(scope, selection['devices'], runtime.adapter.capabilities, self.sim.config['seed'])
        self._pending = None

    def validate(self, command):
        for key, value in command.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isfinite(value):
                raise ValueError('Nonfinite actuator command: '+key)
        return command

    def advance(self, dt_s, command):
        if dt_s != .005 or isinstance(dt_s, bool):
            raise ValueError('Native engines support only 5 ms')
        if self._pending is None:
            raise RuntimeError('Sample engine before advancing')
        command = self.validate(deepcopy(command))
        old_state = self.collision_checkpoint()
        self.sim.kernel.advance_cycle(command)
        self.finish_collision(old_state)
        self.finish_extensions()
        self._pending = None

    def finish_extensions(self):
        sim = self.sim
        sim.advance_task()
        if sim.runtime and sim.runtime.has_filter('motion'):
            motion = dict(x=sim.x,y=sim.y,yaw=sim.yaw,vl=sim.vl,vr=sim.vr)
            if sim._apply('motion',motion) != motion:
                sim.stop()
                raise ValueError('Motion extensions must use actuators and cannot bypass collision constraints')
        status = sim._status()
        result = sim._apply('rules',dict(status=status,penalty_seconds=sim.penalty_seconds))
        if status in ('collision','stopped','timeout','off_track') and result['status'] != status:
            raise ValueError('Rules cannot clear collision or stop states')
        if result['status'] not in {'completed','stopped','collision','timeout','off_track','ready','running','passed'}:
            raise ValueError('Unknown rules status')
        penalty = float(result['penalty_seconds'])
        if not math.isfinite(penalty) or penalty < 0:
            raise ValueError('Penalty must be finite and nonnegative')
        sim.penalty_seconds = penalty
        if result['status'] in ('passed','completed'):
            sim.kernel.status = 'completed' if self.model == 'differential' else 'passed'
        elif result['status'] == 'stopped':
            sim.kernel.status = 'stopped'
        sim._emit('after_step')
        if sim.kernel.tick % 10 == 0:
            sim.samples.append(sim.telemetry())
        if sim.replay:
            sim.replay.frame(sim._last_pixels if sim.workspace_vision else None)
            sim.replay.sample(sim.time,sim.vl,sim.vr,math.degrees(sim.yawrate),
                              final=sim._status() in {'completed','stopped','collision','timeout','off_track'})
            if sim._status() in {'completed','stopped','collision','timeout','off_track'}:
                sim.replay.close(sim._status())
        if sim._status() == 'completed':
            sim._emit('lap',1)
        sim._emit('tick',1)

    def collision_checkpoint(self):
        return None

    def finish_collision(self, checkpoint):
        pass

    def snapshot(self):
        if self.sim is None:
            raise RuntimeError('Reset engine before reading state')
        state = json_value(self.sim.snapshot())
        state['terminal'] = state['status'] in {'completed','stopped','collision','timeout','off_track'}
        state['capabilities'] = self.get_capabilities()
        return state

    def close(self):
        old, self.sim = self.sim, None
        self._pending = None
        runtime, self._runtime = self._runtime, None
        devices, self._devices = self._devices, None
        self._retired.extend(resource for resource in (devices, runtime, old) if resource is not None)
        self._dispose_retired()

    def _dispose_retired(self):
        failed = []
        errors = []
        for resource in self._retired:
            try:
                resource.close()
            except Exception as error:
                failed.append(resource)
                errors.append(str(error))
        self._retired = failed
        if errors:
            raise RuntimeError('Native engine cleanup incomplete: '+'; '.join(errors))

    def stop(self):
        if self.sim is not None:
            self.sim.stop()


class DifferentialEngine(NativeEngine):
    model = 'differential'
    capabilities = {'engine': model, 'actuators': ['left_speed_m_s','right_speed_m_s','fan'],
                    'sensors': ['camera','gyro','encoder'], 'collision': True, 'scene_map': True, 'open_field': True,
                    'track':True, 'map':True, 'course':True, 'route':True,
                    'camera':True, 'gyro':True, 'encoder':True, 'camera_sizes':[[80,60],[188,120]]}

    def native_inputs(self, samples):
        result = deepcopy(samples)
        if self.sim.kernel.workspace_active and result.get('camera_gray') is not None:
            result['camera_gray'] = bytes(result['camera_gray'])
        return result

    def validate(self, command):
        super().validate(command)
        maximum = self.sim.config['max_wheel_speed_m_s']
        for key in ('left_speed_m_s','right_speed_m_s'):
            if type(command.get(key)) not in (int, float) or abs(command[key]) > maximum:
                raise ValueError('Actuator speed out of bounds: '+key)
        if not 0 <= command.get('fan', 0) <= 1:
            raise ValueError('fan must be within [0,1]')
        if type(command.get('enabled')) is not bool:
            raise ValueError('enabled must be boolean')
        return command


class SteeringEngine(NativeEngine):
    model = 'front_steer'
    capabilities = {'engine': model, 'actuators': ['speed_m_s','steer_deg','fan'],
                    'sensors': ['camera','gyro','encoder','magnetic'], 'collision': True, 'scene_map': True, 'open_field': True,
                    'track':True, 'map':True, 'course':True, 'route':True,
                    'camera':True, 'gyro':True, 'encoder':True, 'magnetic':True, 'camera_sizes':[[80,60],[188,120]]}

    def sample_inputs(self, samples):
        return {**samples, 'camera_gray':self.sim._gray().reshape(-1).tolist()}

    def native_inputs(self, samples):
        result = deepcopy(samples)
        pixels = result.pop('camera_gray', None)
        if pixels is not None:
            if not isinstance(pixels, list) or len(pixels) != 4800 or any(type(p) is not int or not 0 <= p <= 255 for p in pixels):
                raise ValueError('Native camera source requires 80x60 gray8 pixels')
            self.sim.legacy.current_frame = {**self.sim.legacy.current_frame, 'mask':pixels}
        return result

    def validate(self, command):
        super().validate(command)
        if 'steer' not in command:
            speed = command.get('speed_m_s', 0.)
            angle = command.get('steer_deg', 0.)
            maximum = self.sim.legacy.cfg['motor_max_speed']
            if type(speed) not in (float, int) or abs(speed) > maximum:
                raise ValueError('speed_m_s exceeds engine limits')
            if type(angle) not in (float, int) or abs(angle) > 35:
                raise ValueError('steer_deg exceeds engine limits')
            fan = command.get('fan', 0.)
            if type(fan) not in (float, int) or not 0 <= fan <= 1:
                raise ValueError('fan must be within [0,1]')
            enabled = command.get('enabled', True)
            if type(enabled) is not bool:
                raise ValueError('enabled must be boolean')
            command = dict(self.sim.legacy.output, steer=2975+angle*self.sim.legacy.cfg['servo_units_per_degree'],
                           left_pwm=speed/maximum*10000, right_pwm=speed/maximum*10000,
                           fan_command=500+fan*500, enabled=int(enabled), gate=0, fault=0)
        for key in ('left_pwm','right_pwm'):
            if type(command.get(key)) not in (int, float) or abs(command[key]) > 10000:
                raise ValueError('PWM exceeds engine limits')
        return command

    def collision_checkpoint(self):
        if self.sim.legacy.course_override is None:
            return None
        old = self.sim.legacy.__dict__.copy()
        old['adc_queue'] = self.sim.legacy.adc_queue.copy()
        old['camera_queue'] = self.sim.legacy.camera_queue.copy()
        lengths = {key: len(old[key]) for key in ('history','trace','events','gate_passes')}
        return old, lengths

    def finish_collision(self, checkpoint):
        if checkpoint is not None:
            self.sim._scene_collision(*checkpoint)


def _definition(engine_type,replay_store):
    if replay_store is None: return EngineDefinition(engine_type)
    def create(): return engine_type(replay_store)
    create.capabilities = engine_type.capabilities
    create.__name__ = engine_type.__name__
    return EngineDefinition(create)


def differential_definition(replay_store=None):
    return _definition(DifferentialEngine,replay_store)


def steering_definition(replay_store=None):
    return _definition(SteeringEngine,replay_store)
