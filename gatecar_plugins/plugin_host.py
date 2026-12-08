"""GateCar 插件宿主：同进程、显式启用、可回滚。"""
import importlib
import importlib.util
import json
import re
import sys
import traceback
import uuid
from pathlib import Path

HOST_VERSION = '1.1'
SCHEMA = 'gatecar.plugin.v1'
MANIFEST_FILE = 'gatecar-plugin.json'
STATE_FILE = 'plugins-state.json'
_ID_RE = re.compile(r'^[a-z][a-z0-9-]{2,47}$')
_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+$')
_REQUIRES_RE = re.compile(r'^(>=|<=|==|>|<)?\s*(\d+(?:\.\d+)*)$')
_MISSING = object()


def _version_tuple(text):
    return tuple(int(part) for part in text.split('.'))


def _version_satisfies(current, spec):
    match = _REQUIRES_RE.fullmatch(spec.strip()) if isinstance(spec, str) else None
    if match is None:
        raise ValueError('插件清单字段 requires.host 格式错误')
    operator = match.group(1) or '=='
    required = _version_tuple(match.group(2))
    have = _version_tuple(current)
    width = max(len(required), len(have))
    required += (0,) * (width - len(required))
    have += (0,) * (width - len(have))
    if operator == '>=':
        return have >= required
    if operator == '<=':
        return have <= required
    if operator == '>':
        return have > required
    if operator == '<':
        return have < required
    return have == required


def _check_manifest(raw, plugin_dir):
    if not isinstance(raw, dict):
        raise ValueError('插件清单必须是 JSON 对象')
    for field in ('schema', 'id', 'name', 'version', 'entry'):
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'插件清单缺少 {field}')
    if raw['schema'] != SCHEMA:
        raise ValueError(f'不支持的插件 schema: {raw["schema"]}')
    if not _ID_RE.fullmatch(raw['id']):
        raise ValueError(f'插件 id 不合法: {raw["id"]}')
    if not _VERSION_RE.fullmatch(raw['version']):
        raise ValueError(f'插件版本应为 x.y.z: {raw["version"]}')
    if 'requires' in raw and not isinstance(raw['requires'], dict):
        raise ValueError('插件清单字段 requires 格式错误')
    if 'requires' in raw and 'host' in raw['requires'] and not isinstance(raw['requires']['host'], str):
        raise ValueError('插件清单字段 requires.host 格式错误')
    provides = raw.get('provides')
    if provides is not None and (not isinstance(provides, list) or not all(isinstance(item, str) for item in provides)):
        raise ValueError('插件清单字段 provides 应为字符串列表')
    entry_rel = raw['entry'].replace('\\', '/')
    if entry_rel.startswith('/') or ':' in entry_rel or '..' in Path(entry_rel).parts:
        raise ValueError(f'插件入口不能跳出插件目录: {entry_rel}')
    if not entry_rel.endswith('.py'):
        raise ValueError(f'插件入口必须是 .py 文件: {entry_rel}')
    root = plugin_dir.resolve()
    entry = (plugin_dir / entry_rel).resolve()
    try:
        entry.relative_to(root)
    except ValueError:
        raise ValueError(f'插件入口不能跳出插件目录: {entry_rel}') from None
    if not entry.is_file():
        raise ValueError(f'插件入口不存在: {entry_rel}')
    return entry


class PluginContext:
    """交给插件 setup(host) 的门面。"""

    def __init__(self, host, plugin_id, root):
        self._host = host
        self._ledger = []
        self._module = None
        self.id = plugin_id
        self.root = str(root)
        self.version = HOST_VERSION

    def log(self, msg):
        print(f'[{self.id}] {msg}', file=sys.stderr)

    def provide(self, name, value, replace=False):
        registry = self._host._provides
        if name in registry and not replace:
            raise ValueError(f'已注册: {name}')
        old = registry.get(name, _MISSING)
        registry[name] = value
        self._ledger.append(('provide', name, old))

    def filter(self, stage, callback):
        from .plugin_extensions import FILTERS
        if stage not in FILTERS or not callable(callback):
            raise ValueError('未知过滤阶段或回调不可调用')
        self.provide(f'filter:{stage}:{self.id}', callback)

    def command(self, name, title, callback, shortcut=''):
        if not callable(callback):
            raise TypeError('命令回调必须可调用')
        self.provide(f'command:{self.id}/{name}', dict(title=title, callback=callback, shortcut=shortcut))

    def panel(self, name, title, html_file):
        path = (Path(self.root) / html_file).resolve()
        path.relative_to(Path(self.root).resolve())
        if not path.is_file() or path.stat().st_size > 262144:
            raise ValueError('插件面板须为不超过 256 KB 的 HTML 文件')
        self.provide(f'panel:{self.id}/{name}', dict(title=title, path=path))

    def vehicle(self, name, title, glb_file):
        path = (Path(self.root) / glb_file).resolve()
        path.relative_to(Path(self.root).resolve())
        if path.suffix.lower() != '.glb' or not path.is_file():
            raise ValueError('车辆模型须为插件内的 GLB 文件')
        self.provide(f'vehicle:{self.id}/{name}', dict(title=title, path=path))

    def theme(self, name, title, variables):
        import re
        if not isinstance(variables, dict) or any(
            not isinstance(key, str) or not re.fullmatch(r'--[a-z][a-z0-9-]*', key)
            or not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?', value)
            for key, value in variables.items()
        ):
            raise ValueError('主题只接受 CSS 变量与十六进制颜色')
        self.provide(f'theme:{self.id}/{name}', dict(title=title, variables=dict(variables)))

    def cleanup(self, callback):
        if not callable(callback):
            raise TypeError('清理回调必须可调用')
        self._ledger.append(('cleanup', callback))

    def require(self, name):
        if name not in self._host._provides:
            raise KeyError(f'未注册: {name}')
        return self._host._provides[name]

    def override(self, target, value):
        parent, attr = self._host._resolve_target(target)
        if not hasattr(parent, attr):
            raise ValueError(f'覆盖目标不存在: {target}')
        old = getattr(parent, attr)
        setattr(parent, attr, value)
        self._ledger.append(('override', parent, attr, old))

    def on(self, event, fn):
        if not callable(fn):
            raise TypeError('监听器必须是可调用对象')
        self._host._listeners.setdefault(event, []).append((self.id, fn))
        self._ledger.append(('listener', event, fn))

    def emit(self, event, *args, **kwargs):
        return self._host.emit(event, *args, **kwargs)


class PluginHost:
    def __init__(self, dir_path, *, capabilities=None):
        self.dir = Path(dir_path).resolve()
        self.state_path = self.dir.parent / STATE_FILE
        self._module_prefix = 'gatecar_plugin_'+uuid.uuid4().hex+'_'
        self._provides = dict(capabilities or {})
        self._listeners = {}
        self._entries = {}
        self._contexts = {}
        self._status = {}
        self._plugin_errors = {}
        self.errors = []
        self._scan()
        self._state = self._load_state()
        for plugin_id, wanted in list(self._state.items()):
            if wanted and plugin_id in self._entries and self._status.get(plugin_id) == 'disabled':
                self.enable(plugin_id, _persist=False)

    def _scan(self):
        for manifest_path in sorted(self.dir.glob('*/' + MANIFEST_FILE)):
            plugin_dir = manifest_path.parent
            raw = None
            error = None
            try:
                raw = json.loads(manifest_path.read_text(encoding='utf-8'))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                error = f'插件清单无法读取: {exc}'
            if raw is not None:
                try:
                    _check_manifest(raw, plugin_dir)
                except ValueError as exc:
                    error = str(exc)
            if isinstance(raw, dict) and isinstance(raw.get('id'), str) and raw.get('id'):
                plugin_id = raw['id']
            else:
                plugin_id = plugin_dir.name
            if plugin_id in self._entries:
                plugin_id = plugin_dir.name
            while plugin_id in self._entries:
                plugin_id += '_'
            self._entries[plugin_id] = {
                'dir': plugin_dir,
                'raw': raw if isinstance(raw, dict) else {},
                'error': error,
            }
            if error:
                self._status[plugin_id] = 'failed'
                self._plugin_errors[plugin_id] = error
            else:
                self._status[plugin_id] = 'disabled'

    def rescan(self):
        """重新扫描插件目录，保留已经成功启用的插件。"""
        previous = {plugin_id: self._status.get(plugin_id, 'disabled') for plugin_id in self._entries}
        self._entries = {}
        self._status = {}
        self._plugin_errors = {}
        self._scan()
        for plugin_id, status in previous.items():
            if status == 'ok' and plugin_id in self._entries and plugin_id in self._contexts:
                self._status[plugin_id] = 'ok'
                self._plugin_errors.pop(plugin_id, None)
        self._save_state()
        return self.list()

    def _load_state(self):
        try:
            raw = json.loads(self.state_path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {key: True for key, value in raw.items() if isinstance(key, str) and value is True}

    def _save_state(self):
        if getattr(self, "_closing", False):
            return
        state = {plugin_id: self._status.get(plugin_id) == 'ok' for plugin_id in self._entries}
        self._state = state
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temporary.replace(self.state_path)
        except OSError:
            pass

    def _fail(self, plugin_id, message, persist=True):
        self._status[plugin_id] = 'failed'
        self._plugin_errors[plugin_id] = message[:2000]
        self._contexts.pop(plugin_id, None)
        if persist:
            self._save_state()

    def _record(self, plugin_id, message):
        text = message[:2000]
        self.errors.append({'plugin': plugin_id, 'error': text})
        print(f'[gatecar:{plugin_id}] {text.splitlines()[-1]}', file=sys.stderr)

    def _resolve_target(self, target):
        if not isinstance(target, str) or '.' not in target:
            raise ValueError(f'覆盖目标不存在: {target}')
        parts = target.split('.')
        module = None
        offset = 0
        for index in range(len(parts) - 1, 0, -1):
            name = '.'.join(parts[:index])
            try:
                module = importlib.import_module(name)
                offset = index
                break
            except ModuleNotFoundError as exc:
                if exc.name != name:
                    raise
        if module is None:
            raise ValueError(f'覆盖目标不存在: {target}')
        parent = module
        for part in parts[offset:-1]:
            if not hasattr(parent, part):
                raise ValueError(f'覆盖目标不存在: {target}')
            parent = getattr(parent, part)
        return parent, parts[-1]

    def _rollback(self, context):
        for item in reversed(context._ledger):
            try:
                if item[0] == 'cleanup':
                    item[1]()
                elif item[0] == 'provide':
                    name, old = item[1], item[2]
                    if old is _MISSING:
                        self._provides.pop(name, None)
                    else:
                        self._provides[name] = old
                elif item[0] == 'override':
                    setattr(item[1], item[2], item[3])
                else:
                    listeners = self._listeners.get(item[1])
                    if listeners:
                        for index, (_, fn) in enumerate(listeners):
                            if fn is item[2]:
                                del listeners[index]
                                break
                        if not listeners:
                            self._listeners.pop(item[1], None)
            except Exception:
                self._record(context.id, traceback.format_exc())
        context._ledger.clear()

    def list(self):
        rows = []
        for plugin_id in self._entries:
            raw = self._entries[plugin_id]['raw']
            status = self._status.get(plugin_id, 'disabled')
            row = {
                'id': plugin_id,
                'name': raw.get('name') if isinstance(raw.get('name'), str) else plugin_id,
                'version': raw.get('version') if isinstance(raw.get('version'), str) else '0.0.0',
                'enabled': status == 'ok',
                'status': status,
            }
            if plugin_id in self._plugin_errors:
                row['error'] = self._plugin_errors[plugin_id]
            rows.append(row)
        return sorted(rows, key=lambda row: row['id'])

    def close(self):
        self._closing = True
        try:
            self.disable_all()
        finally:
            self._closing = False

    def provides(self):
        """当前存活能力的浅拷贝，已回滚的项不会出现。"""
        return dict(self._provides)

    def enable(self, plugin_id, _persist=True):
        entry = self._entries.get(plugin_id)
        if entry is None:
            self.rescan()
            entry = self._entries.get(plugin_id)
        if entry is None:
            return False
        status = self._status.get(plugin_id, 'disabled')
        if status == 'ok' and plugin_id in self._contexts:
            return True
        if status == 'failed':
            return False
        if entry['error']:
            self._fail(plugin_id, entry['error'], _persist)
            return False
        raw = entry['raw']
        requires = raw.get('requires') if isinstance(raw.get('requires'), dict) else {}
        spec = requires.get('host') if isinstance(requires, dict) else None
        if spec:
            try:
                allowed = _version_satisfies(HOST_VERSION, spec)
            except ValueError as exc:
                self._fail(plugin_id, str(exc), _persist)
                return False
            if not allowed:
                self._fail(plugin_id, f'需要本体 {spec}，当前 {HOST_VERSION}', _persist)
                return False
        plugin_dir = entry['dir']
        context = PluginContext(self, plugin_id, plugin_dir)
        module_name = self._module_prefix+plugin_id
        try:
            entry_path = _check_manifest(raw, plugin_dir)
            spec_obj = importlib.util.spec_from_file_location(module_name, entry_path)
            if spec_obj is None or spec_obj.loader is None:
                raise ImportError(f'无法加载插件入口: {raw["entry"]}')
            module = importlib.util.module_from_spec(spec_obj)
            sys.modules[module_name] = module
            spec_obj.loader.exec_module(module)
            setup = getattr(module, 'setup', None)
            if not callable(setup):
                raise ValueError('插件入口缺少 setup(host)')
            setup(context)
            context._module = module
        except Exception:
            self._rollback(context)
            sys.modules.pop(module_name, None)
            self._fail(plugin_id, traceback.format_exc()[:2000], _persist)
            return False
        self._contexts[plugin_id] = context
        self._status[plugin_id] = 'ok'
        self._plugin_errors.pop(plugin_id, None)
        if _persist:
            self._save_state()
        return True

    def disable(self, plugin_id):
        if plugin_id not in self._entries:
            return False
        context = self._contexts.pop(plugin_id, None)
        if context is not None:
            try:
                teardown = getattr(context._module, 'teardown', None)
                if callable(teardown):
                    teardown(context)
            except Exception:
                self._record(plugin_id, traceback.format_exc())
            self._rollback(context)
            sys.modules.pop(self._module_prefix+plugin_id, None)
        self._status[plugin_id] = 'disabled'
        self._plugin_errors.pop(plugin_id, None)
        self._save_state()
        return True

    def enable_all(self):
        return {plugin_id: self.enable(plugin_id) for plugin_id in self._entries}

    def disable_all(self):
        return {plugin_id: self.disable(plugin_id) for plugin_id in self._entries}

    def emit(self, event, *args, **kwargs):
        for plugin_id, fn in list(self._listeners.get(event, [])):
            try:
                fn(*args, **kwargs)
            except Exception:
                self._record(plugin_id, f'事件 {event} 监听器异常: ' + traceback.format_exc())
