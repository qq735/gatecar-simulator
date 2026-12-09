"""V2 service plugins and the application-scoped V1 compatibility module."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import re
import sys
import uuid

from gatecar_kernel import Dependency, Kernel, KernelError, Plugin, Service, VERSION
from gatecar_kernel.contracts import satisfies, version
from .capabilities import compatibility, validate_requirements

SCHEMA = 'gatecar.plugin.v2'
IDENTIFIER = re.compile(r'[a-z][a-z0-9-]{2,47}')


def validate_manifest(raw, directory=None):
    if not isinstance(raw, dict) or raw.get('schema') != SCHEMA:
        raise ValueError('Expected '+SCHEMA)
    if set(raw)-{'schema','id','name','version','entry','requires','provides','inject'}:
        raise ValueError('Unknown V2 manifest fields')
    for field in ('id','name','version','entry'):
        if not isinstance(raw.get(field), str) or not raw[field].strip():
            raise ValueError('V2 manifest missing '+field)
    if not IDENTIFIER.fullmatch(raw['id']) or not 1 <= len(raw['name'].strip()) <= 60:
        raise ValueError('Invalid V2 plugin id/name')
    version(raw['version'])
    entry = raw['entry'].replace('\\','/')
    if entry.startswith('/') or ':' in entry or '..' in Path(entry).parts or not entry.endswith('.py'):
        raise ValueError('V2 entry must be a Python file inside its package')
    if directory is not None:
        root = Path(directory).resolve()
        target = (root/entry).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError('V2 entry does not exist inside package')
    requires = raw.get('requires', {})
    if not isinstance(requires, dict):
        raise ValueError('V2 requires must be an object')
    validate_requirements({k:v for k,v in requires.items() if k != 'kernel'})
    satisfies(VERSION, requires.get('kernel', '>=2.0.0'))
    provides, inject = raw.get('provides', []), raw.get('inject', [])
    if not isinstance(provides, list) or not isinstance(inject, list):
        raise ValueError('V2 provides/inject must be arrays')
    try:
        services = []
        dependencies = []
        for item in provides:
            if not isinstance(item, dict) or set(item) != {'name','version'}:
                raise ValueError('V2 provides entries need name/version')
            services.append(Service(**item))
        for item in inject:
            if not isinstance(item, dict) or not {'name','version'} <= set(item) or set(item)-{'name','version','optional'}:
                raise ValueError('V2 inject entries need name/version and optional boolean')
            dependencies.append(Dependency(**item))
        Plugin(raw['id'], lambda ctx:None, raw['version'], services, dependencies)
    except TypeError as error:
        raise ValueError('Invalid V2 service declaration') from error
    return deepcopy({**raw, 'entry':entry, 'requires':requires, 'provides':provides, 'inject':inject})


class LegacyCatalog:
    """Read-only snapshots, deliberately not an injected simulator or mutable V1 host."""
    def __init__(self, host):
        self._host = host

    def snapshot(self):
        return deepcopy(self._host.list())


class V2Host:
    def __init__(self, kernel, directory, capabilities):
        self.kernel, self.dir = kernel, Path(directory)
        self.capabilities = dict(capabilities)
        self.state_path = self.dir.parent/'plugins-v2-state.json'
        self.persistence_error = ''
        self.records, self.invalid = {}, {}
        self.rescan()
        try:
            state = json.loads(self.state_path.read_text(encoding='utf-8'))
            wanted = [key for key,value in state.items() if value is True and key in self.records] if isinstance(state,dict) else []
        except (OSError,ValueError):
            wanted = []
        if wanted:
            self._enable(wanted, restoring=True)

    def _allowed(self, raw):
        errors = compatibility({k:v for k,v in raw['requires'].items() if k != 'kernel'}, self.capabilities)
        if not satisfies(VERSION, raw['requires'].get('kernel','>=2.0.0')):
            errors.append('Requires kernel '+raw['requires']['kernel']+', current '+VERSION)
        return errors

    def _spec(self, raw, directory):
        def setup(ctx):
            errors = self._allowed(raw)
            if errors:
                raise KernelError('; '.join(errors))
            current = validate_manifest(json.loads((directory/'gatecar-plugin.json').read_text(encoding='utf-8-sig')), directory)
            if current != raw:
                raise KernelError('Manifest changed; rescan/reload before enabling')
            module_name = 'gatecar_v2_'+uuid.uuid4().hex
            spec = importlib.util.spec_from_file_location(module_name, directory/raw['entry'])
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            ctx.cleanup(lambda:sys.modules.pop(module_name, None))
            exec(compile((directory/raw['entry']).read_bytes(),str(directory/raw['entry']),'exec'),module.__dict__)
            callback = getattr(module, 'setup', None)
            if not callable(callback):
                raise KernelError('V2 entry needs setup(ctx)')
            return callback(ctx)
        return Plugin(raw['id'], setup, raw['version'], tuple(Service(**s) for s in raw['provides']),
                      tuple(Dependency(**s) for s in raw['inject']))

    def rescan(self):
        found, invalid = {}, {}
        for path in sorted(self.dir.glob('*/gatecar-plugin.json')):
            data = None
            try:
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                if not isinstance(data,dict) or data.get('schema') != SCHEMA:
                    continue
                raw = validate_manifest(data, path.parent)
                if raw['id'] != path.parent.name:
                    raise ValueError('Installed V2 id must match directory name')
                legacy_ids={row['id'] for row in self.kernel.root.get('legacy.catalog').snapshot()}
                if raw['id'] in legacy_ids:
                    raise ValueError('V2 id conflicts with an existing V1 plugin')
                found[raw['id']] = (raw, path.parent)
            except (ValueError,OSError) as error:
                # V1 malformed packages are diagnosed by the V1 host.
                if path.parent.name in self.records or (isinstance(data,dict) and data.get('schema')==SCHEMA):
                    invalid[path.parent.name] = str(error)
                    self.kernel.events.append(dict(action='manifest-error',plugin=path.parent.name,scope='app',message=str(error)[:2000]))
        for identifier in set(self.records)-set(found):
            if identifier in self.kernel.root.specs:
                self.kernel.root.remove(identifier)
        for identifier in set(found)&set(self.records)&set(self.kernel.root.active):
            # A rescan does not hot-replace an active declaration. Reload does.
            found[identifier]=self.records[identifier]
        self.records, self.invalid = found, invalid
        for identifier,(raw,directory) in found.items():
            if identifier not in self.kernel.root.active:
                self.kernel.root.register(self._spec(raw,directory))
        return self.list()

    def _save(self):
        if not self.records and not self.state_path.exists():
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            state = {identifier:self.kernel.root.states.get(identifier,('disabled',''))[0] in ('active','waiting') for identifier in self.records}
            temporary = self.state_path.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(state),encoding='utf-8')
            temporary.replace(self.state_path)
            self.persistence_error = ''
        except OSError as error:
            self.persistence_error = 'V2 enabled-state could not be saved: '+str(error)
            self.kernel.events.append(dict(action='state-error',plugin='gatecar.v2',scope='app',message=self.persistence_error[:2000]))

    def _enable(self, identifiers, *, restoring=False):
        try:
            errors={identifier:self._allowed(self.records[identifier][0]) for identifier in identifiers}
            if any(errors.values()):
                for identifier,reasons in errors.items():
                    if reasons:self.kernel.root.states[identifier]=('blocked','; '.join(reasons))
                return False
            if restoring:
                return self.kernel.root.restore(*identifiers)
            self.kernel.root.enable(*identifiers)
        except (Exception,SystemExit,GeneratorExit):
            return False
        finally:
            self._save()
        return True

    def enable(self, identifier):
        return identifier in self.records and self._enable([identifier])

    def enable_all(self):
        self._enable(list(self.records))
        return {row['id']:row['enabled'] for row in self.list()}

    def disable(self, identifier):
        if identifier not in self.records:
            return False
        self.kernel.root.disable(identifier)
        self._save()
        return True

    def reload(self, identifier):
        self.disable(identifier)
        self.rescan()
        return self.enable(identifier)

    def update_capabilities(self, capabilities):
        self.capabilities = dict(capabilities)
        for identifier, (raw,_) in self.records.items():
            if identifier in self.kernel.root.active and self._allowed(raw):
                self.kernel.root.disable(identifier)
                self.kernel.root.states[identifier] = ('blocked','; '.join(self._allowed(raw)))
        self._save()

    def list(self):
        rows = []
        for identifier,(raw,_) in self.records.items():
            status,error = self.kernel.root.states.get(identifier,('disabled',''))
            active = self.kernel.root.active.get(identifier)
            row = dict(id=identifier, name=raw['name'], version=active.spec.version if active else raw['version'],
                       schema=SCHEMA, enabled=status=='active', status='ok' if status=='active' else status,
                       requires=raw['requires'], permissions=None, compatibility_errors=self._allowed(raw))
            if error:
                row['error'] = error
            if self.persistence_error:
                row['persistence_warning'] = self.persistence_error
            rows.append(row)
        rows += [dict(id=key,name=key,version='0.0.0',schema=SCHEMA,enabled=False,status='failed',error=value,
                      requires={},permissions=None,compatibility_errors=['Invalid manifest']) for key,value in self.invalid.items()]
        return rows


class PluginHosts:
    """Existing V1 facade plus V2 service lifecycle, backed by one application kernel."""
    def __init__(self, legacy, kernel):
        self.legacy, self.kernel = legacy, kernel
        self.on_change = lambda:None
        def setup(ctx):
            ctx.provide('legacy.catalog', LegacyCatalog(legacy))
            ctx.cleanup(legacy.close)
        kernel.root.register(Plugin('gatecar.legacy',setup,provides=(Service('legacy.catalog'),)))
        kernel.root.enable('gatecar.legacy')
        self.v2 = V2Host(kernel, legacy.dir, legacy.provides().get('engine:capabilities',{}))

    def __getattr__(self, field):
        return getattr(self.legacy, field)

    @property
    def logs(self):
        return list(self.legacy.logs)+[dict(plugin=e['plugin'],message=e['message']) for e in self.kernel.events if e['action']=='log']

    @property
    def errors(self):
        return self.legacy.errors+[dict(plugin=e['plugin'],error=e['message']) for e in self.kernel.events if e['action'].endswith('-error')]

    def _owner(self, identifier):
        if identifier in self.legacy._entries:
            return self.legacy
        return self.v2 if identifier in self.v2.records or identifier in self.v2.invalid else self.legacy

    def list(self):
        rows=self.legacy.list()
        known={row['id'] for row in rows}
        return sorted(rows+[row for row in self.v2.list() if row['id'] not in known],key=lambda row:row['id'])

    def rescan(self):
        self.legacy.rescan()
        self.v2.rescan()
        self.on_change()
        return self.list()

    def _action(self, action, identifier):
        try:return getattr(self._owner(identifier),action)(identifier)
        finally:self.on_change()

    def enable(self, identifier):return self._action('enable',identifier)
    def disable(self, identifier):return self._action('disable',identifier)
    def reload(self, identifier):return self._action('reload',identifier)

    def enable_all(self):
        try:return {**self.legacy.enable_all(),**self.v2.enable_all()}
        finally:self.on_change()

    def disable_all(self):
        return {row['id']:self.disable(row['id']) for row in self.list()}

    def update_capabilities(self, capabilities):
        self.legacy.update_capabilities(capabilities)
        self.v2.update_capabilities(capabilities)
        self.on_change()

    def close(self):
        self.kernel.close()
