"""Replaceable document stores and bounded telemetry; no application imports."""
from collections import deque
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import threading


class MemoryStore:
    def __init__(self):
        self._values = {}
        self._lock = threading.RLock()
        self.closed = False
    def _open(self):
        if self.closed: raise RuntimeError('Storage closed')
    def get(self, key, default=None):
        with self._lock:
            self._open()
            return deepcopy(self._values.get(key, default))
    def put(self, key, value):
        json.dumps(value, allow_nan=False)
        with self._lock:
            self._open()
            self._values[key] = deepcopy(value)
    def delete(self, key):
        with self._lock:
            self._open()
            self._values.pop(key, None)
    def close(self):
        with self._lock:
            self.closed = True
            self._values.clear()


class FileStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.closed = False
    def _open(self):
        if self.closed: raise RuntimeError('Storage closed')
    def _path(self, key):
        import re
        if not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', key):
            raise ValueError('Invalid document key')
        return self.root/(key+'.json')
    def get(self, key, default=None):
        with self._lock:
            self._open()
            path = self._path(key)
            return json.loads(path.read_text(encoding='utf-8')) if path.exists() else deepcopy(default)
    def put(self, key, value):
        data = json.dumps(value, ensure_ascii=False, allow_nan=False)
        with self._lock:
            self._open()
            target = self._path(key)
            fd, name = tempfile.mkstemp(dir=self.root, suffix='.tmp')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f: f.write(data)
                os.replace(name, target)
            finally:
                Path(name).unlink(missing_ok=True)
    def delete(self, key):
        with self._lock:
            self._open()
            self._path(key).unlink(missing_ok=True)
    def close(self):
        with self._lock: self.closed = True


class Telemetry:
    """Bounded history: slow clients receive a gap marker, never an unbounded queue."""
    def __init__(self, capacity=256):
        if type(capacity) is not int or capacity < 1: raise ValueError('capacity must be positive')
        self._items = deque(maxlen=capacity)
        self._seq = 0
        self._lock = threading.Lock()
        self.closed = False
    def publish(self, topic, payload):
        data = deepcopy(payload)
        json.dumps(data, allow_nan=False)
        with self._lock:
            if self.closed: raise RuntimeError('Telemetry closed')
            self._seq += 1
            self._items.append(dict(sequence=self._seq, topic=topic, payload=data))
    def read(self, after=0):
        with self._lock:
            return dict(sequence=self._seq, gap=bool(self._items and after < self._items[0]['sequence']-1),
                        events=deepcopy([x for x in self._items if x['sequence'] > after]))
    def close(self):
        with self._lock:
            self.closed = True
            self._items.clear()
