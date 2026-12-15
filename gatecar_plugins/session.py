"""Serialized simulation cycles, independent of rendering and transport."""
from ._data_copy import deepcopy
import json
import threading
import time
import inspect
from collections import deque

from .simulation_contracts import EngineDefinition, timestep


def synchronous(value):
    if inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value):
        if inspect.iscoroutine(value) or inspect.isgenerator(value): value.close()
        raise ValueError('Engine methods must be synchronous')
    return value


def snapshot(value):
    # Detached JSON data: consumers cannot mutate engine state through snapshots.
    if not isinstance(value, dict):
        raise ValueError('Engine snapshot must be a JSON object')
    json.dumps(value, allow_nan=False)
    return deepcopy(value)


class Session:
    def __init__(self, definition, *, dt_s=.005, execution=None, scope=None, selection=None):
        if not isinstance(definition, EngineDefinition):
            raise ValueError('Expected engine contract v1')
        self.definition = definition
        self._dt_s = timestep(dt_s, definition)
        self._lock = threading.RLock()
        self._engine = None
        self.state = 'paused'
        self.tick = 0
        self.error = ''
        self._driver = None
        self._retired = []
        self.cleanup_errors = []
        self._last_snapshot = None
        self.execution = execution
        self.scope = scope
        self._bound_offers = scope.services() if scope else {}
        self.selection = deepcopy(selection or {})
        self._config, self._scene = {}, {}
        self.frames = deque(maxlen=2048)

    @property
    def config(self):
        with self._lock: return deepcopy(self._config)

    @property
    def scene(self):
        with self._lock: return deepcopy(self._scene)

    def reconfigure(self, *, config=None, scene=None, selection=None, definition=None, clear_controller=False):
        if self.execution: self.execution.sync()
        with self._lock:
            previous_definition, previous_selection = self.definition, self.selection
            if definition is not None:
                if self.scope and not any(row['value'] is definition for row in self._bound_offers.values()):
                    raise ValueError('Engine is not bound; rebuild application to add providers')
                timestep(self.dt_s,definition)
                self.definition = definition
            if selection is not None: self.selection = deepcopy(selection)
            if clear_controller:
                self.selection = {k:v for k,v in self.selection.items() if k != 'controller'}
            base = {} if definition is not None and definition is not previous_definition else self._config
            updated = {**base,**(config or {})}
            updated = {k:v for k,v in updated.items() if v is not None}
            try: return self.reset(updated,self._scene if scene is None else scene,_refresh=False)
            except BaseException:
                self.definition, self.selection = previous_definition, previous_selection
                raise

    def recording_snapshot(self):
        with self._lock:
            return dict(frames=deepcopy(list(self.frames)),result=self._summary(),
                        metadata=dict(config=deepcopy(self._config),scene=deepcopy(self._scene),services=deepcopy(self.selection)))

    def describe_scene(self):
        with self._lock:
            self._open()
            describe = getattr(self._engine,'describe_scene',None)
            return snapshot(describe()) if describe else {}

    def execution_diagnostics(self):
        return self.execution.describe() if self.execution else {'hooks':[],'trace':[]}

    def prepare_run(self, ticks, command=None):
        if type(ticks) is not int or ticks < 0: raise ValueError('ticks must be a nonnegative integer')
        request = {'ticks':ticks,'command':command}
        if self.execution:
            self.execution.sync()
            request = snapshot(self.execution.apply('run',request,refresh=False))
            if type(request.get('ticks')) is not int or request['ticks'] < 0:
                raise ValueError('Run hooks must return a nonnegative integer tick count')
        return request

    def advance(self, owner, command=None):
        return self.step(command,_driver=owner,_refresh=False)

    def compatibility_read(self, callback):
        with self._lock:
            self._open()
            return callback(self._engine)

    def compatibility_call(self, callback):
        with self._lock:
            self._open()
            if self._driver is not None: raise RuntimeError('Pause and finish scheduler before compatibility operations')
            previous_tick = self.tick
            try:
                result = callback(self._engine)
            except Exception as error:
                self.state,self.error = 'error',str(error)
                stop = getattr(self._engine,'stop',None)
                if stop:
                    try: stop()
                    except Exception as cleanup: self.cleanup_errors.append(str(cleanup))
                raise
            else:
                self.state = 'paused'
                return result
            finally:
                invalidate = getattr(self._engine,'invalidate_sample',None)
                clock = getattr(self._engine,'clock_tick',None)
                if invalidate: invalidate()
                if clock: self.tick = clock()
                if self.tick < previous_tick: self.frames.clear()
                try:
                    self._last_snapshot = snapshot(synchronous(self._engine.snapshot()))
                    normalized=self._last_snapshot.get('config')
                    if isinstance(normalized,dict):self._config={**self._config,**deepcopy(normalized)}
                except Exception as error:
                    if self.state != 'error': raise
                    self.cleanup_errors.append(str(error))

    def maintenance(self, callback):
        self.pause()
        return self.compatibility_call(lambda engine:callback())

    @property
    def dt_s(self):
        return self._dt_s

    def claim_driver(self, owner):
        with self._lock:
            self._open()
            if self._driver is not None:
                raise RuntimeError('Session already has a driver')
            self._driver = owner

    def release_driver(self, owner):
        with self._lock:
            if self._driver is owner:
                self._driver = None

    def finish_driver(self, owner):
        with self._lock:
            self.pause()
            result = self._summary()
            self.release_driver(owner)
            return result

    def _summary(self, engine_error=''):
        return dict(state=self.state, tick=self.tick, time_s=self.tick*self.dt_s,
                    error=self.error, engine=deepcopy(self._last_snapshot),
                    engine_error=engine_error, cleanup_errors=list(self.cleanup_errors))

    def _open(self):
        if self.state == 'closed':
            raise RuntimeError('Session closed')

    def reset(self, config=None, scene=None, *, _refresh=True):
        if config is not None and not isinstance(config,dict): raise ValueError('config must be an object')
        if scene is not None and not isinstance(scene,dict): raise ValueError('scene must be an object')
        # Resolve service metadata before the session lock: disposal holds the
        # kernel lock and may wait for this session's current cycle to finish.
        if self.execution and _refresh: self.execution.sync()
        offers = self._bound_offers
        class BoundScope:
            closed = False
            def services(self, prefix=''):
                return {k:v for k,v in offers.items() if k.startswith(prefix)}
            def get(self, service): return offers[service]['value']
        with self._lock:
            self._open()
            if self._driver is not None:
                raise RuntimeError('Pause and finish scheduler before resetting')
            old_state = self.state
            self.state = 'paused'
            candidate = None
            requested_config = deepcopy(self._config if config is None else config)
            requested_scene = deepcopy(self._scene if scene is None else scene)
            try:
                if self.execution:
                    request = snapshot(self.execution.apply('reset',{'config':requested_config,'scene':requested_scene},refresh=False))
                    requested_config,requested_scene = request['config'],request['scene']
                    if not isinstance(requested_config,dict) or not isinstance(requested_scene,dict): raise ValueError('Reset hooks must preserve configuration objects')
                candidate = synchronous(self.definition.create())
                for method in ('reset', 'sample', 'advance', 'snapshot', 'close'):
                    if not callable(getattr(candidate, method, None)):
                        raise ValueError('Engine missing method: '+method)
                synchronous(candidate.reset(deepcopy(requested_config),deepcopy(requested_scene)))
                if self.selection or 'legacy.host' in offers:
                    bind = getattr(candidate,'bind_services',None)
                    if not callable(bind):
                        if self.selection: raise ValueError('Engine does not support selected business services')
                    else: bind(BoundScope(),deepcopy(self.selection))
                prepared_snapshot = snapshot(synchronous(candidate.snapshot()))
                activate = getattr(candidate,'activate',None)
                if callable(activate): synchronous(activate())
            except BaseException:
                if candidate is not None:
                    self._retired.append(candidate)
                    self._dispose_retired()
                if old_state == 'error': self.state = 'error'
                raise
            old, self._engine = self._engine, candidate
            self.tick, self.error = 0, ''
            self._last_snapshot = prepared_snapshot
            self._config, self._scene = requested_config, requested_scene
            self.frames.clear()
            compact = {key:deepcopy(prepared_snapshot[key]) for key in ('state','camera_gray','status','capabilities') if key in prepared_snapshot}
            self.frames.append(dict(tick=0,time_s=0.,state='paused',engine=compact or deepcopy(prepared_snapshot)))
            if old is not None:
                self._retired.append(old)
                self._dispose_retired()
            return self._summary()

    def _dispose_retired(self):
        remaining = []
        for engine in self._retired:
            try: synchronous(engine.close())
            except Exception as error:
                remaining.append(engine)
                self.cleanup_errors.append(str(error))
        self._retired = remaining

    def run(self):
        with self._lock:
            self._open()
            if self._engine is None or self.state == 'error':
                raise RuntimeError('Reset session before running')
            self.state = 'running'

    def pause(self):
        with self._lock:
            if self.state == 'running':
                self.state = 'paused'

    def step(self, command=None, *, dt_s=None, _driver=None, _refresh=True):
        """One cycle. Sample at t, apply command over [t,t+dt], then commit time.

        v1 bootstrap accepts an explicit command. Sensor/controller pipeline binding
        is introduced with native engine migration; it is not hidden inside engines.
        """
        if self.execution and _refresh: self.execution.sync()
        with self._lock:
            self._open()
            if self._driver is not _driver:
                raise RuntimeError('Session is owned by another driver')
            if _driver is not None and self.state != 'running':
                return self.snapshot()
            timestep(self.dt_s if dt_s is None else dt_s, self.definition)
            if dt_s is not None and dt_s != self.dt_s:
                raise ValueError('Session timestep is fixed until reconstruction')
            if self._engine is None or self.state == 'error':
                raise RuntimeError('Reset session before stepping')
            if self._last_snapshot and self._last_snapshot.get('terminal',False):
                self.state = 'paused'
                return self._summary()
            try:
                output = snapshot(command) if command is not None else None
                samples = snapshot(synchronous(self._engine.sample(self.tick*self.dt_s)))
                if output is None:
                    control = getattr(self._engine, 'control', None)
                    controller = control if control else lambda samples: {}
                    if self.execution:
                        samples = snapshot(self.execution.apply('input', samples, refresh=False))
                        samples = snapshot(self.execution.apply('sensors', samples, refresh=False))
                        output = snapshot(self.execution.apply('controller', samples, default=controller, refresh=False))
                    else: output = snapshot(synchronous(controller(samples)))
                if self.execution: output = snapshot(self.execution.apply('output', output, refresh=False))
                validate = getattr(self._engine,'validate',None)
                if validate: output = snapshot(synchronous(validate(output)))
                synchronous(self._engine.advance(self.dt_s, output))
                self.tick += 1
                result = self.snapshot()
                if result['engine'].get('terminal',False):
                    self.state = 'paused'
                    result['state'] = 'paused'
                result['samples'] = samples
                engine = result['engine']
                if self.tick % 10 == 0 or engine.get('terminal',False):
                    compact = {key:deepcopy(engine[key]) for key in ('state','camera_gray','status','capabilities') if key in engine}
                    if not compact: compact = deepcopy(engine)
                    self.frames.append(dict(tick=self.tick,time_s=self.tick*self.dt_s,state=self.state,engine=compact))
                return result
            except Exception as error:
                self.state, self.error = 'error', str(error)
                stop = getattr(self._engine,'stop',None)
                if stop:
                    try: stop()
                    except Exception as stop_error: self.cleanup_errors.append(str(stop_error))
                raise

    def latest_engine_snapshot(self):
        """Read the last complete cycle without blocking a running driver."""
        # Each publication replaces the whole detached packet. A reader can
        # copy its reference while the driver prepares the next packet.
        if self.state == 'running':
            published = self._last_snapshot
            if published is not None:
                return deepcopy(published)
        return self.snapshot()['engine']

    def snapshot(self):
        with self._lock:
            self._open()
            engine_error = ''
            try:
                if self._engine: self._last_snapshot = snapshot(synchronous(self._engine.snapshot()))
            except Exception as error:
                if self.state != 'error': raise
                engine_error = str(error)
            return self._summary(engine_error)

    def close(self):
        with self._lock:
            self.state = 'closed'
            engine, self._engine = self._engine, None
            if engine is not None:
                self._retired.append(engine)
            self._dispose_retired()
            if self._retired: raise RuntimeError('Engine cleanup incomplete: '+self.cleanup_errors[-1])


class BatchScheduler:
    """Single serialized batch driver; it owns no threads or simulation state."""
    def __init__(self, session, *, realtime=False):
        self.session = session
        self._lock = threading.Lock()
        self.closed = False
        self._closing = threading.Event()
        self.realtime = realtime

    def run(self, ticks, command=None):
        if type(ticks) is not int or ticks < 0:
            raise ValueError('ticks must be a nonnegative integer')
        # Freeze hook discovery for a run before taking driver locks. Selected
        # hook providers are declared dependencies, so their unload first stops
        # this scheduler/session rather than disposing a live hook callback.
        request = self.session.prepare_run(ticks,command)
        ticks,command = request['ticks'],request['command']
        if not self._lock.acquire(blocking=False):
            raise RuntimeError('Scheduler already advancing')
        try:
            if self.closed or self._closing.is_set():
                raise RuntimeError('Scheduler closed')
            self.session.claim_driver(self)
            try:
                self.session.run()
                started = time.monotonic()
                for index in range(ticks):
                    if self._closing.is_set() or self.session.state != 'running':
                        break
                    self.session.advance(self, command)
                    if self.realtime:
                        self._closing.wait(max(0,started+(index+1)*self.session.dt_s-time.monotonic()))
            finally:
                result = self.session.finish_driver(self)
            return result
        finally:
            self._lock.release()

    def wait_idle(self, timeout=5):
        if not self._lock.acquire(timeout=timeout):
            raise RuntimeError('Scheduler has not finished pausing')
        self._lock.release()

    def close(self):
        self._closing.set()
        with self._lock:
            self.closed = True
            if self.session.state != 'closed':
                self.session.pause()
