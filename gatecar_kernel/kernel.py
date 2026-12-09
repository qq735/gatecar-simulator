"""Transactional activation, scoped injection and dependent-first disposal."""
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import inspect
import threading
import time
from types import MappingProxyType

from .contracts import DependencyError, KernelError, Plugin, name, satisfies


@dataclass(eq=False)
class Instance:
    scope: object
    spec: Plugin
    bindings: dict = field(default_factory=dict)
    values: dict = field(default_factory=dict)
    effects: list = field(default_factory=list)
    listeners: dict = field(default_factory=dict)
    alive: bool = True
    sealed: bool = False


class Context:
    """Only declared dependencies are available; registrations belong to this instance."""
    def __init__(self, instance):
        self._instance = instance

    def _check(self):
        if not self._instance.alive:
            raise KernelError('Plugin context has been disposed')

    @property
    def id(self):
        return self._instance.spec.id

    @property
    def scope(self):
        return self._instance.scope.path

    def require(self, service):
        with self._instance.scope.kernel._lock:
            self._check()
            if service not in self._instance.bindings:
                raise KernelError('Undeclared dependency: '+service)
            binding = self._instance.bindings[service]
            return None if binding is None else binding.values[service]

    def provide(self, service, value):
        with self._instance.scope.kernel._lock:
            self._check()
            if self._instance.sealed:
                raise KernelError('Services can only be provided during setup')
            if service not in {x.name for x in self._instance.spec.provides}:
                raise KernelError('Undeclared service: '+service)
            if service in self._instance.values:
                raise KernelError('Service already provided: '+service)
            self._instance.values[service] = value

    def cleanup(self, callback):
        with self._instance.scope.kernel._lock:
            self._check()
            if not callable(callback) or inspect.iscoroutinefunction(callback):
                raise KernelError('Cleanup must be synchronous and callable')
            self._instance.effects.append(callback)

    def on(self, event, callback):
        with self._instance.scope.kernel._lock:
            self._check()
            name(event)
            if not callable(callback) or inspect.iscoroutinefunction(callback):
                raise KernelError('Listener must be synchronous and callable')
            self._instance.listeners.setdefault(event, []).append(callback)

    def log(self, message):
        with self._instance.scope.kernel._lock:
            self._check()
            self._instance.scope.kernel._record('log', self._instance, str(message))


class Scope:
    def __init__(self, kernel, identifier, parent=None, providers=None):
        name(identifier)
        self.kernel, self.parent = kernel, parent
        self.path = identifier if parent is None else parent.path+'/'+identifier
        self.providers = MappingProxyType(dict(providers or {}))
        for service, plugin in self.providers.items():
            name(service)
            name(plugin)
        self.specs, self.active, self.states, self.children = {}, {}, {}, {}
        self.closed = False

    def child(self, identifier, *, providers=None):
        with self.kernel._change():
            self._check()
            if identifier in self.children:
                raise KernelError('Scope already exists: '+identifier)
            child = Scope(self.kernel, identifier, self, providers)
            self.children[identifier] = child
            self.kernel._scopes.append(child)
            return child

    def _check(self):
        if self.closed:
            raise KernelError('Scope has been closed: '+self.path)

    def register(self, plugin):
        with self.kernel._change():
            self._check()
            if not isinstance(plugin, Plugin):
                raise TypeError('Expected Plugin contract')
            if plugin.id in self.active:
                raise KernelError('Disable plugin before replacing its declaration: '+plugin.id)
            self.specs[plugin.id] = plugin
            reason=self.kernel._waiting.get((self,plugin.id))
            self.states[plugin.id] = ('waiting',reason) if reason else ('disabled','')

    def enable(self, *identifiers):
        with self.kernel._change():
            self._check()
            self.kernel._activate(self, identifiers)
            self.kernel._resume()

    def disable(self, identifier):
        with self.kernel._change():
            self._check()
            if identifier not in self.specs:
                raise KernelError('Unknown plugin: '+identifier)
            self.kernel._stop({self.active[identifier]} if identifier in self.active else set())
            self.kernel._waiting.pop((self, identifier), None)
            self.states[identifier] = ('disabled', '')
            self.kernel._resume()

    def restore(self, *identifiers):
        """Restore a previously requested profile without forgetting absent dependencies."""
        with self.kernel._change():
            self._check()
            try:
                self.kernel._activate(self, identifiers)
            except DependencyError as error:
                for identifier in identifiers:
                    if identifier not in self.active:
                        self.kernel._waiting[(self,identifier)] = str(error)
                        self.states[identifier] = ('waiting',str(error))
                return False
            self.kernel._resume()
            return True

    def remove(self, identifier):
        self.disable(identifier)
        with self.kernel._change():
            self.specs.pop(identifier)
            self.states.pop(identifier, None)

    def get(self, service):
        with self.kernel._lock:
            self._check()
            binding = self.kernel._find(self, service, {}, optional=False)
            return binding.values[service]

    def services(self, prefix=''):
        """Snapshot visible service offers for host discovery, retaining local shadowing.

        Values are trusted in-process references, never a serializable diagnostics API.
        This does not extend a plugin Context's declared injection permissions.
        """
        with self.kernel._lock:
            self._check()
            result = {}
            scope = self
            while scope is not None:
                local = {s.name for i in scope.active.values() for s in i.spec.provides}
                for service in sorted(local):
                    if service.startswith(prefix) and service not in result:
                        instance = self.kernel._find(scope, service, {}, optional=False)
                        declaration = next(s for s in instance.spec.provides if s.name == service)
                        result[service] = dict(provider=instance.spec.id, version=declaration.version,
                                               value=instance.values[service])
                scope = scope.parent
            return result

    def try_services(self, prefix=''):
        """Return visible offers, or None while another thread changes lifecycle.

        Hosts may keep a prior read-only catalog rather than blocking a worker
        that the lifecycle thread is currently joining during disposal.
        """
        if not self.kernel._lock.acquire(blocking=False):
            return None
        try:
            return {} if self.closed else self.services(prefix)
        finally:
            self.kernel._lock.release()

    def emit(self, event, *args):
        """Notifications flow from this scope to its ancestors, never to siblings."""
        with self.kernel._lock:
            self._check()
            name(event)
            self.kernel._dispatching += 1
            try:
                scope = self
                while scope is not None:
                    for instance in tuple(scope.active.values()):
                        for callback in tuple(instance.listeners.get(event, ())):
                            try:
                                result = callback(*args)
                                self.kernel._sync_result(result)
                            except Exception as error:
                                self.kernel._record('event-error', instance, str(error) or type(error).__name__)
                    scope = scope.parent
            finally:
                self.kernel._dispatching -= 1

    def close(self):
        with self.kernel._change():
            if self.closed:
                return
            descendants = [s for s in self.kernel._scopes if s is self or s.path.startswith(self.path+'/')]
            self.kernel._stop({i for s in descendants for i in s.active.values()})
            for scope in reversed(descendants):
                scope.closed = True
                self.kernel._waiting = {k:v for k,v in self.kernel._waiting.items() if k[0] is not scope}
                self.kernel._scopes.remove(scope)
            if self.parent is not None:
                self.parent.children.pop(self.path.rsplit('/', 1)[-1], None)


class Kernel:
    def __init__(self, *, providers=None):
        self._lock = threading.RLock()
        self._changing = False
        self._dispatching = 0
        self._waiting = {}
        self.events = deque(maxlen=200)
        self._failed_cleanup = []
        self.root = Scope(self, 'app', providers=providers)
        self._scopes = [self.root]

    @contextmanager
    def _change(self):
        with self._lock:
            if self._changing or self._dispatching:
                raise KernelError('Lifecycle mutation during setup/cleanup/event dispatch is not allowed')
            self._changing = True
            try:
                yield
            finally:
                self._changing = False

    @staticmethod
    def _sync_result(result):
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise KernelError('Async callbacks are not supported by this synchronous kernel')

    def _record(self, action, instance, message=''):
        self.events.append(dict(action=action, plugin=instance.spec.id, scope=instance.scope.path,
                                message=message[:2000]))

    def _find(self, scope, service, pending, *, optional):
        current = scope
        while current is not None:
            candidates = [i for i in current.active.values() if any(s.name == service for s in i.spec.provides)]
            candidates += [i for i in pending.values() if i.scope is current and any(s.name == service for s in i.spec.provides)]
            if candidates:
                selected = current.providers.get(service)
                if selected is not None:
                    candidates = [i for i in candidates if i.spec.id == selected]
                if len(candidates) != 1:
                    raise DependencyError(f'{scope.path}: select one provider for {service}; candidates: '+', '.join(i.spec.id for i in candidates))
                return candidates[0]
            current = current.parent
        if optional:
            return None
        raise DependencyError(f'{scope.path}: missing service {service}; enable its provider in the same batch or an ancestor')

    def _activate(self, scope, identifiers):
        pending = {}
        for identifier in identifiers:
            if identifier not in scope.specs:
                raise KernelError('Unknown plugin: '+identifier)
            if identifier not in scope.active:
                pending[identifier] = Instance(scope, scope.specs[identifier])
        order, visiting = [], []

        def visit(instance):
            if instance in order:
                return
            if instance in visiting:
                raise DependencyError('Dependency cycle: '+' -> '.join(i.spec.id for i in visiting+[instance]))
            visiting.append(instance)
            for dependency in instance.spec.inject:
                provider = self._find(scope, dependency.name, pending, optional=dependency.optional)
                if provider is not None:
                    actual = next(s.version for s in provider.spec.provides if s.name == dependency.name)
                    if not satisfies(actual, dependency.version):
                        if dependency.optional:
                            provider = None
                        else:
                            raise DependencyError(f'{instance.spec.id}: {dependency.name} requires {dependency.version}, got {actual} from {provider.spec.id}')
                instance.bindings[dependency.name] = provider
                if provider in pending.values():
                    visit(provider)
            visiting.pop()
            order.append(instance)

        started = []
        try:
            # Check unconsumed duplicate services as well, before any setup effect.
            for instance in pending.values():
                for service in instance.spec.provides:
                    self._find(scope, service.name, pending, optional=False)
            for instance in pending.values():
                visit(instance)
            for instance in order:
                started.append(instance)
                begin = time.perf_counter()
                result = instance.spec.setup(Context(instance))
                self._sync_result(result)
                if result is not None:
                    raise KernelError('setup must return None; register disposal with ctx.cleanup')
                missing = {s.name for s in instance.spec.provides}-instance.values.keys()
                if missing:
                    raise KernelError(instance.spec.id+' did not provide: '+', '.join(sorted(missing)))
                instance.sealed = True
                self._record('prepared', instance, f'{(time.perf_counter()-begin)*1000:.3f} ms')
        except BaseException as error:
            for instance in reversed(started):
                self._dispose(instance)
            for instance in pending.values():
                instance.alive = False
                key=(scope,instance.spec.id)
                message=str(error) or type(error).__name__
                if isinstance(error,DependencyError) and key in self._waiting:
                    self._waiting[key]=message
                    scope.states[instance.spec.id]=('waiting',message)
                else:
                    self._waiting.pop(key,None)
                    scope.states[instance.spec.id] = ('blocked' if isinstance(error, DependencyError) else 'failed', message)
                self._record('activation-error',instance,str(error) or type(error).__name__)
            raise
        for instance in order:
            scope.active[instance.spec.id] = instance
            scope.states[instance.spec.id] = ('active', '')
            self._waiting.pop((scope, instance.spec.id), None)
            self._record('enabled', instance)

    def _dispose(self, instance):
        instance.alive = False
        for callback in reversed(instance.effects):
            try:
                self._sync_result(callback())
            except BaseException as error:
                self._record('cleanup-error', instance, str(error) or type(error).__name__)
                self._failed_cleanup.append((instance,callback))
        instance.effects.clear()
        instance.listeners.clear()
        instance.values.clear()
        self._record('disposed', instance)

    def _stop(self, targets):
        closing = set(targets)
        active = [i for scope in self._scopes for i in scope.active.values()]
        changed = True
        while changed:
            changed = False
            for instance in active:
                if instance not in closing and any(p in closing for p in instance.bindings.values()):
                    closing.add(instance)
                    changed = True
        order = []
        def stop(instance):
            if instance in order:
                return
            for dependent in active:
                if dependent in closing and instance in dependent.bindings.values():
                    stop(dependent)
            order.append(instance)
        for instance in active:
            if instance in closing:
                stop(instance)
        for instance in order:
            instance.scope.active.pop(instance.spec.id)
            self._dispose(instance)
            reason = 'Dependency provider was disabled' if instance not in targets else ''
            instance.scope.states[instance.spec.id] = ('waiting' if reason else 'disabled', reason)
            if reason:
                self._waiting[(instance.scope, instance.spec.id)] = reason

    def _resume(self):
        progress = True
        while progress:
            progress = False
            for scope, identifier in tuple(self._waiting):
                if scope.closed or identifier not in scope.specs:
                    self._waiting.pop((scope, identifier), None)
                    continue
                try:
                    self._activate(scope, [identifier])
                except DependencyError as error:
                    self._waiting[(scope, identifier)] = str(error)
                    scope.states[identifier] = ('waiting', str(error))
                except (Exception,SystemExit,GeneratorExit):
                    self._waiting.pop((scope, identifier), None)
                else:
                    progress = True

    def describe(self):
        with self._lock:
            return dict(scopes=[dict(path=s.path, providers=dict(s.providers), plugins=[dict(
                id=p.id, version=p.version, state=s.states[p.id][0], error=s.states[p.id][1],
                provides=[dict(name=x.name, version=x.version) for x in p.provides],
                inject=[dict(name=x.name, version=x.version, optional=x.optional,
                    provider=(s.active[p.id].bindings[x.name].scope.path+'/'+s.active[p.id].bindings[x.name].spec.id
                              if p.id in s.active and s.active[p.id].bindings[x.name] is not None else None)) for x in p.inject]
            ) for p in s.specs.values()]) for s in self._scopes], events=list(self.events), pending_cleanup=len(self._failed_cleanup))

    def retry_cleanup(self):
        """Retry failed disposers without losing their owned resource references."""
        with self._change():
            pending, self._failed_cleanup = self._failed_cleanup, []
            for instance, callback in pending:
                try: self._sync_result(callback())
                except BaseException as error:
                    self._failed_cleanup.append((instance,callback))
                    self._record('cleanup-error',instance,str(error) or type(error).__name__)
            return len(self._failed_cleanup)

    def close(self):
        self.root.close()
        self.retry_cleanup()
