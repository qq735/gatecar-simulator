"""Versioned GateCar plugins, isolated from application engine internals."""
__all__ = ['PluginRuntime']


def __getattr__(name):
    if name == 'PluginRuntime':
        from .runtime import PluginRuntime
        return PluginRuntime
    raise AttributeError(name)
