"""Stable simulation and UI extension points for GateCar code plugins."""
from copy import deepcopy
import json

FILTERS = frozenset({
    'config', 'map', 'course', 'route', 'camera', 'sensors',
    'control', 'motion', 'rules', 'snapshot', 'export',
})


def apply(host, stage, sim, value, eligible=None):
    if host is None:
        return value
    for name, callback in host.provides().items():
        if not name.startswith('filter:' + stage + ':'):
            continue
        if eligible is not None and not eligible(name):continue
        try:
            candidate = callback(sim, deepcopy(value))
            if candidate is not None:
                if stage=='snapshot':
                    if not isinstance(candidate,dict):raise ValueError('snapshot 过滤器须返回对象')
                    json.dumps(candidate,allow_nan=False)
                value = candidate
        except Exception as error:
            host._record(name, str(error))
    return value


def inventory(host):
    result = dict(panels=[], commands=[], themes=[], vehicles=[])
    for name, entry in host.provides().items():
        prefix, _, identifier = name.partition(':')
        if prefix == 'panel' and isinstance(entry, dict):
            result['panels'].append(dict(id=identifier, title=entry['title']))
        elif prefix == 'command' and isinstance(entry, dict):
            result['commands'].append(dict(id=identifier, title=entry['title'],
                                           shortcut=entry.get('shortcut', '')))
        elif prefix == 'theme' and isinstance(entry, dict):
            result['themes'].append(dict(id=identifier, title=entry['title'], variables=entry['variables']))
        elif prefix == 'vehicle' and isinstance(entry, dict):
            result['vehicles'].append(dict(id=identifier, title=entry['title'],
                                           url='/api/plugin-asset?id=' + identifier))
    return result
