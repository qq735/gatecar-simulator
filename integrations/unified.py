"""Compatibility facade; vehicle implementations belong to engine plugins.

New applications inject an implementation factory. The default preserves the
existing desktop API while the configuration assembly selects engine.* services.
"""


class UnifiedSimulator:
    def __init__(self, track, replay_store=None, *, factory=None):
        if factory is None:
            from gatecar_plugins.engines.legacy_app import UnifiedSimulator as factory
        object.__setattr__(self, '_implementation', factory(track, replay_store))

    def __getattr__(self, name):
        return getattr(self._implementation, name)

    @property
    def __dict__(self):
        # Introspection and temporary attribute overrides must see the same
        # instance namespace that __setattr__ writes to.
        return self._implementation.__dict__

    def __setattr__(self, name, value):
        if name == '_implementation':
            object.__setattr__(self, name, value)
        else:
            setattr(self._implementation, name, value)

    def __delattr__(self, name):
        delattr(self._implementation, name)


def __getattr__(name):
    if name in ('UnifiedAdapter', 'PluginView', 'LegacyWorkspace', 'DT', 'TERMINAL', 'ALIASES'):
        from gatecar_plugins.engines import legacy_app
        return getattr(legacy_app, name)
    raise AttributeError(name)
