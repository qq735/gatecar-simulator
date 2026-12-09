"""Existing scene/sensor/controller managers without an HTTP or market runtime."""
from copy import deepcopy
from types import SimpleNamespace


class CatalogBridge:
    def __init__(self, scope, capabilities, legacy=None):
        self.capabilities = dict(capabilities)
        self.legacy = legacy
        records = {}
        for offer in scope.services().values():
            records.setdefault(offer['provider'], ({'version':offer.get('plugin_version',offer['version']), 'requires':{}}, None))
        self.v2 = SimpleNamespace(records=records)
        self.logs = []

    def provides(self):
        return {**(self.legacy.provides() if self.legacy else {}), 'engine:capabilities':self.capabilities}

    def update_capabilities(self, value):
        self.capabilities = dict(value)
        if self.legacy:
            self.legacy.update_capabilities(value)

    def _record(self, action, message):
        self.logs.append((action, message))
        if self.legacy:
            self.legacy.host._record(action,message)


class RuntimeBridge:
    def __init__(self, scope, sim):
        from .legacy_app import UnifiedAdapter
        from gatecar_plugins.scenes import Scenes
        from gatecar_plugins.sensors import Sensors
        from gatecar_plugins.controllers import Controllers
        self.adapter = UnifiedAdapter(lambda handler:sim)
        self.adapter.capabilities = {**self.adapter.capabilities, 'active_engine':sim.drive_model,
                                     'magnetic':sim.drive_model == 'front_steer'}
        self.kernel = SimpleNamespace(root=scope)
        self.legacy = scope.services().get('legacy.host',{}).get('value')
        if self.legacy:
            self.legacy.update_capabilities(self.adapter.capabilities,self.adapter)
        self.plugin_host = CatalogBridge(scope, self.adapter.capabilities,self.legacy)
        self.closed = False
        self._reset_depth = 0
        self._host_pending = False
        self._scene_recovery = False
        self.scenes = Scenes(self)
        self.sensors = Sensors(self)
        self.controllers = Controllers(self)

    def has_filter(self, stage):
        return bool(self.legacy and any(key.startswith('filter:'+stage+':') for key in self.legacy.provides()))

    def apply(self, stage, sim, value):
        return self.legacy.apply(stage,sim,value,self.adapter.capabilities) if self.legacy else value

    def emit(self, event, sim, *args):
        if self.legacy:
            self.legacy.emit(event,sim,args,self.adapter.capabilities)

    def _sync_plugin_formats(self):
        pass

    def _host_changed(self):
        pass

    def scene_metadata(self):
        return deepcopy(self.scenes.selected)

    def close(self):
        if self.closed:
            return
        try:
            if self.controllers.current:
                self.controllers.current.close()
        finally:
            self.sensors.session.close()
        self.closed = True
