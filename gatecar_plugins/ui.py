"""Versioned UI contributions. DOM and resource ownership stay outside the kernel."""
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import inspect
import json
import threading
from urllib.parse import quote, unquote


SCHEMA = 'gatecar.ui.v1'
KINDS = frozenset({'shell', 'page', 'panel', 'menu', 'editor'})


class UIStaleError(RuntimeError):
    code = 'UI_STALE_REGISTRATION'
    status = 409


class Handle:
    def __init__(self, close):
        self._close = close

    def close(self):
        close, self._close = self._close, None
        if close:
            close()


def _path(path):
    if not isinstance(path, str) or not path or path.startswith(('/', '\\')):
        raise ValueError('UI asset path must be relative')
    parts = path.split('/')
    if any(p in ('', '.', '..') for p in parts) or '\\' in path or ':' in path or '?' in path or '#' in path:
        raise ValueError('Invalid UI asset path')
    return path


def validate(value):
    if not isinstance(value, dict) or value.get('schema') != SCHEMA or value.get('kind') not in KINDS:
        raise ValueError('Expected gatecar.ui.v1 contribution')
    if not isinstance(value.get('title'), str) or not value['title'].strip():
        raise ValueError('UI contribution needs a title')
    if set(value)-{'schema', 'kind', 'title', 'slot', 'order', 'entry', 'html', 'assets', 'legacy'}:
        raise ValueError('Unknown UI contribution fields')
    if 'slot' in value and (not isinstance(value['slot'], str) or not value['slot']):
        raise ValueError('UI slot must be a nonempty string')
    if type(value.get('order', 0)) is not int:
        raise ValueError('UI order must be integer')
    if value['kind'] == 'shell' and not isinstance(value.get('html'), str):
        raise ValueError('A UI shell provides HTML')
    legacy = value.get('legacy', False)
    if type(legacy) is not bool:
        raise ValueError('legacy must be boolean')
    assets = value.get('assets', {})
    if not isinstance(assets, dict):
        raise ValueError('UI assets must be a map')
    for path, asset in assets.items():
        _path(path)
        if not isinstance(asset, dict) or set(asset) != {'body', 'mime'}:
            raise ValueError('UI assets need body and mime')
        if not isinstance(asset['body'], (str, bytes)) or not isinstance(asset['mime'], str) or any(c in asset['mime'] for c in '\r\n'):
            raise ValueError('Invalid UI asset body or MIME type')
    entry = value.get('entry')
    if entry is not None:
        if legacy:
            if not isinstance(entry, str) or not entry.startswith('/api/plugin-panel?id='):
                raise ValueError('Legacy panels must use the V1 panel endpoint')
        elif _path(entry) not in assets:
            raise ValueError('UI entry must refer to a contributed asset')
    if value['kind'] != 'shell' and entry is None:
        raise ValueError('UI contribution needs a frontend entry')
    return deepcopy(value)


def legacy_contributions(host):
    """Bridge V1 isolated panels into V2 slots without granting iframe privileges."""
    result = {}
    for service, value in host.provides().items():
        if service.startswith('panel:') and isinstance(value, dict):
            identifier = service.split(':', 1)[1]
            result['legacy:'+identifier] = dict(
                schema=SCHEMA, kind='panel', title=value['title'], slot='plugins', legacy=True,
                entry='/api/plugin-panel?id='+quote(identifier, safe=''))
    return result


@dataclass
class Registration:
    provider: str
    version: str
    source: object
    generation: int
    descriptor: dict


class UIHost:
    def __init__(self, scope=None, legacy=None):
        self.scope = scope
        self.legacy = legacy
        self._lock = threading.RLock()
        self._registrations = {}
        self._watchers = set()
        self._sequence = 0
        self.revision = 0
        self.closed = False
        self.errors = deque(maxlen=100)

    def _notify(self, invalidated, callbacks, revision):
        event = dict(type='ui.changed', revision=revision, invalidated=invalidated)
        for callback in callbacks:
            try:
                result = callback(deepcopy(event))
                if inspect.isawaitable(result):
                    if inspect.iscoroutine(result): result.close()
                    raise ValueError('UI lifecycle listeners must be synchronous')
            except Exception as error:
                self.errors.append(str(error))

    def watch(self, callback):
        with self._lock:
            if self.closed:
                raise RuntimeError('UI host closed')
            if not callable(callback) or inspect.iscoroutinefunction(callback):
                raise ValueError('UI listener must be synchronous')
            self._watchers.add(callback)
        def remove():
            with self._lock: self._watchers.discard(callback)
        return Handle(remove)

    def sync(self):
        # Do not acquire the kernel lock while holding the UI lock: a plugin
        # cleanup may already hold the kernel lock and call UIHost.close().
        if self.scope is not None and not self.scope.closed:
            reader = getattr(self.scope,'try_services',None) or self.scope.services
            offers = reader('ui.')
            if offers is None: return
        else: offers = {}
        offers = {name: row for name, row in offers.items()
                  if isinstance(row['value'], dict) and row['value'].get('schema') == SCHEMA}
        if self.legacy is not None:
            for name, value in legacy_contributions(self.legacy).items():
                # V1 descriptor dictionaries are synthesized each time. Compare
                # content below, rather than manufacturing a reload each poll.
                offers[name] = dict(provider='gatecar.legacy', version='1.0.0', value=value)
        notification = None
        with self._lock:
            if self.closed:
                return
            invalidated = []
            changed = False
            for name, registration in list(self._registrations.items()):
                offer = offers.get(name)
                same = offer is not None and registration.provider == offer['provider'] and registration.version == offer['version']
                same = same and (registration.source is offer['value'] or (name.startswith('legacy:') and registration.descriptor == offer['value']))
                if not same:
                    invalidated.append(dict(service=name, generation=registration.generation))
                    del self._registrations[name]
                    changed = True
            for name, offer in offers.items():
                if name in self._registrations:
                    continue
                try:
                    descriptor = validate(offer['value'])
                except ValueError as error:
                    self.errors.append(name+': '+str(error))
                    continue
                self._sequence += 1
                self._registrations[name] = Registration(offer['provider'], offer['version'], offer['value'], self._sequence, descriptor)
                changed = True
            if changed:
                self.revision += 1
                notification = invalidated, tuple(self._watchers), self.revision
        if notification is not None:
            self._notify(*notification)

    def catalog(self):
        self.sync()
        with self._lock:
            entries = []
            for name, registration in self._registrations.items():
                descriptor = {key: deepcopy(value) for key, value in registration.descriptor.items() if key not in ('assets', 'html')}
                if descriptor.get('entry') and not descriptor.get('legacy'):
                    descriptor['entry'] = f'/api/ui/assets/{quote(name, safe="")}/{registration.generation}/{descriptor["entry"]}'
                entries.append(dict(service=name, provider=registration.provider, version=registration.version,
                                    generation=registration.generation, descriptor=descriptor))
            return dict(revision=self.revision, contributions=sorted(entries, key=lambda e: (e['descriptor'].get('order', 0), e['service'])))

    def require(self, service, generation):
        self.sync()
        with self._lock:
            registration = self._registrations.get(service)
            if self.closed or type(generation) is not int or registration is None or registration.generation != generation:
                raise UIStaleError('UI registration expired; refresh contributions')
            return deepcopy(registration.descriptor)

    def assert_current(self, service, generation):
        self.require(service, generation)

    def shell(self):
        self.sync()
        with self._lock:
            candidates = [(name, item) for name, item in self._registrations.items() if item.descriptor['kind'] == 'shell']
            if not candidates:
                raise LookupError('No UI shell enabled')
            # A single ui.shell service is selected by normal kernel providers.
            # Distinct shell services are ambiguous and require explicit assembly.
            if len(candidates) != 1:
                raise ValueError('Select exactly one UI shell')
            return candidates[0][1].descriptor['html']

    def asset(self, path):
        path = path.removeprefix('/api/ui/assets/')
        parts = path.split('/', 2)
        if len(parts) != 3 or not parts[1].isdigit():
            raise UIStaleError('Invalid UI asset registration')
        descriptor = self.require(unquote(parts[0]), int(parts[1]))
        asset = descriptor.get('assets', {}).get(_path(unquote(parts[2])))
        if asset is None:
            raise FileNotFoundError('UI asset does not exist')
        body = asset['body']
        return (body.encode('utf-8') if isinstance(body, str) else body), asset['mime']

    def close(self):
        with self._lock:
            if self.closed:
                return
            invalidated = [dict(service=name, generation=reg.generation) for name, reg in self._registrations.items()]
            self.closed = True
            self._registrations.clear()
            self.revision += 1
            callbacks = tuple(self._watchers)
            revision = self.revision
            self._watchers.clear()
        self._notify(invalidated, callbacks, revision)
