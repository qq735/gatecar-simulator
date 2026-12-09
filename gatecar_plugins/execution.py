"""Synchronous, fail-closed hooks around data and controller decisions.

No hook wraps physical advancement. A takeover replaces only a controller's
command; final validation and engine collision constraints always remain downstream.
"""
from collections import deque
from ._data_copy import deepcopy
from dataclasses import dataclass
import inspect
import threading
import time


STAGES = frozenset({'input', 'sensors', 'controller', 'output', 'run', 'reset'})


class ExecutionError(RuntimeError):
    pass


class ExecutionRejected(ExecutionError):
    code = 'EXECUTION_REJECTED'


@dataclass(frozen=True)
class Decision:
    action: str
    value: object = None
    reason: str = ''


def rewrite(value): return Decision('rewrite', value)
def reject(reason): return Decision('reject', reason=str(reason))
def takeover(command): return Decision('takeover', command)


def _sync(value):
    if inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value):
        if inspect.iscoroutine(value) or inspect.isgenerator(value): value.close()
        raise ExecutionError('Execution hooks must return synchronously')
    return value


class HookHandle:
    def __init__(self, close): self._close = close
    def close(self):
        close, self._close = self._close, None
        if close: close()


class ExecutionChain:
    def __init__(self, scope=None, *, trace_limit=200):
        self.scope = scope
        self._lock = threading.RLock()
        self._hooks = {}
        self._offers = {}
        self._dispatching = False
        self._call = 0
        self._traces = deque(maxlen=trace_limit)
        self.closed = False

    def register(self, identifier, stage, callback, *, order=0, provider='', cleanup=None):
        if stage not in STAGES or not callable(callback) or inspect.iscoroutinefunction(callback) or type(order) is not int:
            raise ValueError('Invalid synchronous execution hook')
        if not isinstance(identifier, str) or not identifier:
            raise ValueError('Hook needs an identifier')
        with self._lock:
            if self.closed: raise ExecutionError('Execution chain closed')
            if self._dispatching: raise ExecutionError('Cannot change hooks during execution')
            if identifier in self._hooks: raise ValueError('Duplicate execution hook')
            entry = dict(stage=stage, callback=callback, order=order, provider=provider)
            self._hooks[identifier] = entry
        def remove():
            with self._lock:
                if self._dispatching: raise ExecutionError('Cannot change hooks during execution')
                if self._hooks.get(identifier) is entry: self._hooks.pop(identifier)
        handle = HookHandle(remove)
        if cleanup is not None:
            try:
                cleanup(handle.close)
            except BaseException:
                handle.close()
                raise
        return handle

    def sync(self):
        offers = self.scope.services('execution.') if self.scope is not None and not self.scope.closed else {}
        offers = {name: row for name, row in offers.items() if isinstance(row['value'], dict) and row['value'].get('schema') == 'gatecar.execution.hook.v1'}
        with self._lock:
            if self.closed: return
            if self._dispatching: raise ExecutionError('Cannot reconcile during execution')
            for name, previous in list(self._offers.items()):
                row = offers.get(name)
                if row is None or row['value'] is not previous['value'] or row['provider'] != previous['provider']:
                    self._hooks.pop(name, None)
                    self._offers.pop(name)
            for name, row in offers.items():
                if name in self._offers: continue
                value = row['value']
                if set(value)-{'schema', 'stage', 'callback', 'order'}:
                    raise ValueError('Unknown execution hook fields')
                self.register(name, value.get('stage'), value.get('callback'), order=value.get('order', 0), provider=row['provider'])
                self._offers[name] = row

    def apply(self, stage, value, *, context=None, default=None, refresh=True):
        """default is the controller call; a controller takeover skips it once."""
        if stage not in STAGES or (default is not None and stage != 'controller'):
            raise ValueError('Invalid execution stage/default')
        if refresh:
            self.sync()
        with self._lock:
            if self.closed: raise ExecutionError('Execution chain closed')
            if self._dispatching: raise ExecutionError('Execution chain is not reentrant')
            self._dispatching = True
            self._call += 1
            call = self._call
            try:
                hooks = sorted(((name, entry) for name, entry in self._hooks.items() if entry['stage'] == stage), key=lambda pair: (pair[1]['order'], pair[0]))
                if not hooks:
                    # Keep the same isolation boundary without copying an
                    # untouched intermediate value a second time.
                    if default is None:
                        return deepcopy(value)
                    return deepcopy(_sync(default(deepcopy(value))))
                current = deepcopy(value)
                taken = False
                for name, entry in hooks:
                    started = time.monotonic()
                    trace = dict(call=call, stage=stage, hook=name, provider=entry['provider'])
                    try:
                        decision = _sync(entry['callback'](deepcopy(current), deepcopy(context or {})))
                        if decision is None:
                            trace['action'] = 'pass'
                        elif not isinstance(decision, Decision) or decision.action not in ('rewrite', 'reject', 'takeover'):
                            raise ExecutionError('Hook must return Decision or None')
                        else:
                            trace['action'] = decision.action
                            if decision.action == 'reject':
                                raise ExecutionRejected(decision.reason or 'Execution rejected by '+name)
                            if decision.action == 'takeover':
                                if stage != 'controller' or default is None:
                                    raise ExecutionError('Only controller decisions may be taken over')
                                current, taken = deepcopy(decision.value), True
                                # A takeover decides this call. Later hooks must
                                # use the output stage to validate or rewrite it.
                                break
                            current = deepcopy(decision.value)
                    except Exception as error:
                        trace.update(action='reject' if isinstance(error, ExecutionRejected) else 'error', error=str(error))
                        raise
                    finally:
                        trace['elapsed_s'] = time.monotonic()-started
                        self._traces.append(trace)
                if default is not None and not taken:
                    current = _sync(default(deepcopy(current)))
                return deepcopy(current)
            finally:
                self._dispatching = False

    def cycle(self, samples, controller, validate, advance, *, context=None, refresh=True):
        """Convenience runner. validate and advance cannot be intercepted."""
        if refresh:
            self.sync()
        inputs = self.apply('input', samples, context=context, refresh=False)
        processed = self.apply('sensors', inputs, context=context, refresh=False)
        command = self.apply('controller', processed, context=context, default=controller, refresh=False)
        command = self.apply('output', command, context=context, refresh=False)
        validated = _sync(validate(command))
        return _sync(advance(validated))

    def describe(self):
        with self._lock:
            return dict(hooks=[dict(id=name, stage=row['stage'], order=row['order'], provider=row['provider']) for name, row in self._hooks.items()], trace=deepcopy(list(self._traces)))

    def close(self):
        with self._lock:
            if self._dispatching: raise ExecutionError('Cannot close during execution')
            self.closed = True
            self._hooks.clear()
            self._offers.clear()
