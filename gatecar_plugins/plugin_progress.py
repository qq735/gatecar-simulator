"""Live counters scoped to one HTTP request and one GateCar runtime."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
from threading import Lock

HEADER = 'X-GateCar-Transfer'
_current = ContextVar('plugin_transfer', default=None)


class Transfers:
    """No filenames, review tokens or completed operations are retained."""
    def __init__(self):
        self._lock = Lock()
        self._active = {}

    def snapshot(self, key):
        with self._lock:
            return self._active.get(key, {}).copy()

    @contextmanager
    def track(self, key):
        if key is None:
            yield True
            return
        with self._lock:
            accepted = bool(re.fullmatch('[0-9a-f]{32}', key)) and key not in self._active
            if accepted:
                self._active[key] = {}
        if not accepted:
            yield False
            return
        token = _current.set((self, key))
        try:
            yield True
        finally:
            _current.reset(token)
            with self._lock:
                del self._active[key]


def stage(name, total=None):
    """Return an optional byte counter for a streaming copy."""
    context = _current.get()
    if context is None:
        return None
    transfers, key = context
    state = dict(stage=name, loaded=0, total=total)
    with transfers._lock:
        transfers._active[key] = state

    def advance(count):
        with transfers._lock:
            state['loaded'] += count
    return advance
