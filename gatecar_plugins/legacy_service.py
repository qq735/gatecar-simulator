"""V1 extension host as a replaceable service, without a second plugin kernel."""
from copy import deepcopy
from pathlib import Path
import threading

from .capabilities import compatibility
from .plugin_extensions import apply as apply_filters, inventory
from .plugin_host import PluginHost


PANEL_CSP = "sandbox allow-scripts allow-downloads; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'"


class AdapterProxy:
    """Keep V1 require('app') references valid across engine reconstruction."""
    def __init__(self, target):
        self.target = target
    def __getattr__(self, name):
        return getattr(self.target, name)


class LegacyService:
    def __init__(self, root, capabilities=None):
        self._lock = threading.RLock()
        self.closed = False
        self.root = Path(root)
        self.host = None
        self._adapter = None
        if capabilities is not None:
            self.update_capabilities(capabilities)

    def _open(self):
        if self.closed:
            raise RuntimeError('Legacy host closed')

    def provides(self):
        with self._lock:
            self._open()
            return self.host.provides() if self.host is not None else {}

    def list(self):
        with self._lock:
            self._open()
            return self.host.list() if self.host is not None else []

    def inventory(self):
        with self._lock:
            self._open()
            return inventory(self.host) if self.host is not None else dict(panels=[],commands=[],themes=[],vehicles=[])

    def enable(self, identifier):
        with self._lock:
            self._open()
            if self.host is None: raise RuntimeError('Bind an engine before enabling V1 plugins')
            return self.host.enable(identifier)

    def disable(self, identifier):
        with self._lock:
            self._open()
            if self.host is None: raise RuntimeError('Bind an engine before disabling V1 plugins')
            return self.host.disable(identifier)

    def reload(self, identifier):
        with self._lock:
            self._open()
            if self.host is None: raise RuntimeError('Bind an engine before reloading V1 plugins')
            return self.host.reload(identifier)

    def rescan(self):
        with self._lock:
            self._open()
            return self.host.rescan() if self.host is not None else []

    def update_capabilities(self, capabilities, adapter=None):
        with self._lock:
            self._open()
            if self.host is None:
                values = {'engine:capabilities':dict(capabilities)}
                if adapter is not None:
                    self._adapter = AdapterProxy(adapter)
                    values['app'] = self._adapter
                self.host = PluginHost(self.root, capabilities=values)
                return
            # Eligibility is evaluated for every model-specific call below.
            # Candidate reset must not irreversibly unload extensions from the
            # still-valid old engine before its transaction has committed.
            # A prepared candidate is not the live application yet. Its own
            # RuntimeBridge holds candidate capabilities; activate() publishes
            # the adapter only after the session accepts the new instance.

    def activate(self, capabilities, adapter):
        with self._lock:
            self._open()
            if self.host is None:
                self.update_capabilities(capabilities, adapter)
            self.host._provides['engine:capabilities'] = dict(capabilities)
            if self._adapter is None:
                self._adapter = AdapterProxy(adapter)
                self.host._provides['app'] = self._adapter
            else:
                self._adapter.target = adapter

    def _eligible(self, identifier, capabilities):
        entry = self.host._entries.get(identifier)
        return bool(entry and not entry['error'] and not compatibility(entry['raw'].get('requires',{}),capabilities))

    def apply(self, stage, sim, value, capabilities):
        from .engines.legacy_app import PluginView
        with self._lock:
            self._open()
            return apply_filters(self.host,stage,PluginView(sim),value,
                                 lambda name:self._eligible(name.rsplit(':',1)[-1],capabilities))

    def emit(self, event, sim, args, capabilities):
        from .engines.legacy_app import PluginView
        with self._lock:
            self._open()
            self.host.emit_filtered(event,lambda identifier:self._eligible(identifier,capabilities),PluginView(sim),*args)

    def command(self, identifier, arguments, session):
        from .engines.legacy_app import PluginView
        def invoke(engine):
            sim = getattr(engine,'sim',None)
            if sim is None:
                raise ValueError('Selected engine has no V1 compatibility view')
            with self._lock:
                self._open()
                values = self.host.provides() if self.host is not None else {}
                value = values.get('command:'+identifier)
                if not isinstance(value,dict) or not self._eligible(identifier.split('/',1)[0],self.host.provides().get('engine:capabilities',{})):
                    raise ValueError('Legacy command unavailable')
                return value['callback'](PluginView(sim),deepcopy(arguments))
        # The session contract owns serialization, pause checks, failure state
        # and cache/clock reconciliation; alternate session providers can
        # implement it without exposing their private storage or locks.
        operation = getattr(session,'compatibility_call',None)
        if not callable(operation): raise RuntimeError('Session does not support V1 commands')
        return operation(invoke)

    def panel(self, identifier):
        with self._lock:
            self._open()
            if self.host is None: raise FileNotFoundError('Legacy panel unavailable')
            value = self.host.provides().get('panel:'+identifier)
            if not isinstance(value,dict):
                raise FileNotFoundError('Legacy panel unavailable')
            return value['path'].read_bytes(), PANEL_CSP

    def asset(self, identifier):
        with self._lock:
            self._open()
            if self.host is None: raise FileNotFoundError('Legacy vehicle unavailable')
            value = self.host.provides().get('vehicle:'+identifier)
            if not isinstance(value,dict):
                raise FileNotFoundError('Legacy vehicle unavailable')
            return value['path'].read_bytes()

    def state(self, session):
        from .engines.legacy_app import PluginView
        def read(engine):
            sim = getattr(engine,'sim',None)
            if sim is None:
                raise ValueError('Selected engine has no V1 compatibility view')
            return PluginView(sim).snapshot()
        operation = getattr(session,'compatibility_read',None)
        if not callable(operation): raise RuntimeError('Session does not support V1 state')
        return operation(read)

    def close(self):
        with self._lock:
            if self.closed:
                return
            if self.host is not None:
                self.host.close()
            self.closed = True
