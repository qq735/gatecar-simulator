"""GateCar plugin contracts: data formats and installable code plugins."""
import base64
import binascii
import hashlib
import io
import json
import math
import re
import shutil
import stat
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from . import plugin_host as host_contract
from .plugin_progress import stage
from .map_schema import SPECS, validate_map
from .plugin_storage import (MAX_ARCHIVE_BYTES, MAX_ARCHIVE_ENTRIES, MAX_EXTRACTED_BYTES,
                            MAX_INSTALLED, check_limit, copy_directory, copy_stream,
                            cleanup_temporary as _cleanup_temporary)

API_PREFIX = '/api/plugins/v1'
MAX_DATA_BYTES = 65536
MAX_PLUGIN_BYTES = 4 * ((MAX_ARCHIVE_BYTES + 2) // 3) + 1024 if MAX_ARCHIVE_BYTES else 0
MAX_TRACK_BYTES = 4 * 1024 * 1024
ARCHIVE_FORMAT = 'gatecar.archive.v1'
TRACK_FORMAT = 'gatecar.track.v1'
TRACK_FILE = 'gatecar-track.json'
SCHEMA = 'gatecar.scenario.v1'
CODE_SCHEMA = host_contract.SCHEMA
from .v2 import SCHEMA as V2_SCHEMA, validate_manifest as validate_v2
CODE_SCHEMAS = (CODE_SCHEMA, V2_SCHEMA)
CODE_MANIFEST = host_contract.MANIFEST_FILE


class _CodePackage(dict):
    """Normalized code plugin that keeps the package it was inspected from.

    The marketplace inspects a package and confirms it in a later request; the
    source bytes (or directory) let that confirmation install without a second
    download.
    """

    def __init__(self, record, *, archive=None, directory=None, temporary=None, prepared=False):
        super().__init__(record)
        self.archive = archive
        self.directory = directory
        self.temporary = temporary
        self.prepared = prepared

    def close(self):
        if self.temporary is not None:
            self.temporary.cleanup()
            self.temporary = None
from .paths import BUILD_ROOT, PLUGIN_ROOT

LIBRARY = BUILD_ROOT / 'plugins-v1.json'
IDENTIFIER = re.compile(r'[a-z][a-z0-9-]{2,47}')
FORMAT_ID = re.compile(r'[a-z][a-z0-9.-]{2,63}')
CLOSED_METERS = .05

FORMATS = {
    TRACK_FORMAT: dict(title='声明式赛道数据', file=TRACK_FILE),
}
FORMAT_IDS = {ARCHIVE_FORMAT, TRACK_FORMAT}
_ACTIVE_FORMATS = ContextVar('gatecar_plugin_formats', default=None)


def current_formats():
    selected = _ACTIVE_FORMATS.get()
    return FORMATS if selected is None else selected


@contextmanager
def format_scope(registry):
    token = _ACTIVE_FORMATS.set(registry)
    try:
        yield
    finally:
        _ACTIVE_FORMATS.reset(token)


def register_format(format_id, parser):
    """Register a plugin-supplied parser: parser(dict) -> track description."""
    if not isinstance(format_id, str) or not FORMAT_ID.fullmatch(format_id):
        raise ValueError('格式 ID 应为 3–64 位小写字母、数字、点或短横线')
    if format_id in (ARCHIVE_FORMAT, TRACK_FORMAT, *CODE_SCHEMAS):
        raise ValueError('不能覆盖内置格式')
    if not callable(parser):
        raise ValueError('格式解析器必须可调用')
    current_formats()[format_id] = dict(title=format_id, parser=parser)
    if _ACTIVE_FORMATS.get() is None:FORMAT_IDS.add(format_id)
    return format_id


def unregister_format(format_id):
    """Remove a parser registered by register_format; built-ins stay put."""
    if format_id in (ARCHIVE_FORMAT, TRACK_FORMAT):
        raise ValueError(f'内置格式无法注销：{format_id}')
    if format_id not in current_formats():
        raise ValueError(f'未注册该格式：{format_id}')
    current_formats().pop(format_id, None)
    if _ACTIVE_FORMATS.get() is None:FORMAT_IDS.discard(format_id)


def _number(value, message):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(message)
    return float(value)


def _validate_track(data):
    if not isinstance(data, dict):
        raise ValueError('赛道描述应为 JSON 对象')
    if data.get('format') != TRACK_FORMAT:
        raise ValueError(f'赛道格式应为 {TRACK_FORMAT}')
    name = data.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ValueError('赛道缺少 name，名称应为 1–60 个字')
    width = _number(data.get('width_m'), 'width_m 应为 0.2–1.5 米之间的数值')
    if not .2 <= width <= 1.5:
        raise ValueError('width_m 应为 0.2–1.5 米之间的数值')
    points = data.get('points')
    if not isinstance(points, list):
        raise ValueError('赛道缺少 points（至少 16 个 [x,y] 点）')
    if len(points) < 16:
        raise ValueError('赛道 points 至少需要 16 个点')
    clean = []
    for point in points:
        if (not isinstance(point, (list, tuple)) or len(point) != 2
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in point)):
            raise ValueError('赛道 points 的每一项都应为 [x,y] 数值')
        clean.append([float(point[0]), float(point[1])])
    if math.dist(clean[0], clean[-1]) > CLOSED_METERS:
        raise ValueError(f'赛道 points 首尾必须闭合（首尾距离不超过 {CLOSED_METERS:g} 米）')
    tags = data.get('tags')
    if tags is not None and (not isinstance(tags, list) or len(tags) != len(clean)
                             or any(not isinstance(tag, str) for tag in tags)):
        raise ValueError('tags 应为与 points 等长的字符串数组，或省略')
    elements = data.get('elements')
    if elements is not None:
        if not isinstance(elements, list):
            raise ValueError('elements 应为数组，或省略')
        for element in elements:
            if (not isinstance(element, dict) or set(element) != {'type', 's'}
                    or not isinstance(element['type'], str)
                    or type(element['s']) not in (int, float) or not math.isfinite(element['s'])):
                raise ValueError('elements 的每一项都应为 {"type": 字符串, "s": 数值}')
    track = dict(format=TRACK_FORMAT, name=name.strip(), width_m=width, points=clean)
    if tags is not None:
        track['tags'] = list(tags)
    if elements is not None:
        track['elements'] = [dict(type=element['type'], s=float(element['s'])) for element in elements]
    return track


def _code_record(raw, plugin_dir=None):
    """Validate a gatecar.plugin.v1 manifest and build the library record."""
    if not isinstance(raw, dict):
        raise ValueError('插件清单应为 JSON 对象')
    plugin = raw.get('plugin',raw)
    if isinstance(plugin,dict) and plugin.get('schema')==V2_SCHEMA:
        normalized=validate_v2(plugin,plugin_dir)
        if 'plugin' in raw and (set(raw)!={'schema','id','name','kind','plugin'} or raw.get('schema')!=SCHEMA or raw.get('kind')!='code' or raw.get('id')!=normalized['id']):
            raise ValueError('V2 代码插件记录与清单不一致')
        display_name=raw.get('name') if 'plugin' in raw else normalized['name']
        if not isinstance(display_name,str) or not 1<=len(display_name.strip())<=60:
            raise ValueError('V2 插件名称应为 1–60 个字')
        return dict(schema=SCHEMA,id=normalized['id'],name=display_name.strip(),kind='code',plugin=normalized)
    if 'plugin' not in raw and raw.get('schema') != CODE_SCHEMA:
        raise ValueError(f'不支持的插件 schema: {raw.get("schema")}')
    if plugin_dir is not None:
        host_contract._check_manifest(raw, plugin_dir)
    plugin = raw['plugin'] if 'plugin' in raw else raw
    if not isinstance(plugin, dict):
        raise ValueError('插件清单应为 JSON 对象')
    if 'plugin' in raw:
        if set(raw) != {'schema', 'id', 'name', 'kind', 'plugin'}:
            raise ValueError('代码插件记录只接受 schema、id、name、kind 和 plugin 五个字段')
        if raw.get('kind') != 'code':
            raise ValueError("插件记录 kind 应为 'code'")
    values = []
    for field in ('id', 'name', 'version', 'entry'):
        value = plugin.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'插件清单缺少 {field}')
        values.append(value)
    identifier, name, version, entry = values
    if not host_contract._ID_RE.fullmatch(identifier):
        raise ValueError(f'插件 id 不合法: {identifier}')
    if not 1 <= len(name.strip()) <= 60:
        raise ValueError('插件名称应为 1–60 个字')
    if not host_contract._VERSION_RE.fullmatch(version):
        raise ValueError(f'插件版本应为 x.y.z: {version}')
    entry_rel = entry.replace('\\', '/')
    if (entry_rel.startswith('/') or ':' in entry_rel or '..' in Path(entry_rel).parts
            or not entry_rel.endswith('.py')):
        raise ValueError(f'插件入口不能跳出插件目录: {entry_rel}')
    if 'plugin' in raw and raw.get('id') != identifier:
        raise ValueError('代码插件记录 ID 与清单不一致')
    display_name = raw['name'].strip() if 'plugin' in raw else name.strip()
    declaration = dict(id=identifier, name=name.strip(), version=version, entry=entry_rel)
    host_contract.validate_permissions(plugin)
    if 'permissions' in plugin:declaration['permissions']=list(plugin['permissions'])
    if 'requires' in plugin:
        requirements = plugin['requires']
        if not isinstance(requirements, dict):
            raise ValueError('插件清单字段 requires 格式错误')
        if 'host' in requirements:
            required = requirements['host']
            host_contract._version_satisfies(host_contract.HOST_VERSION, required)
        host_contract.validate_requirements(requirements)
        declaration['requires'] = dict(requirements)
    return dict(schema=SCHEMA, id=identifier, name=display_name, kind='code', plugin=declaration)


def manifest(data):
    if not isinstance(data, dict) or not {'schema', 'id', 'name'} <= set(data):
        raise ValueError('插件记录只接受 schema、id、name 以及 map 或 track')
    if data['schema'] != SCHEMA:
        raise ValueError(f'仅支持 {SCHEMA}')
    identifier, name = data['id'], data['name']
    if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
        raise ValueError('插件 ID 应为 3–48 位小写字母、数字或短横线，以字母开头')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ValueError('插件名称应为 1–60 个字')
    kind = data.get('kind', 'map')
    if kind == 'map':
        if set(data) - {'kind', 'editor_html'} != {'schema', 'id', 'name', 'map'}:
            raise ValueError('地图插件只接受 schema、id、name 和 map 四个字段')
        layout = data['map']
        if not isinstance(layout, dict) or set(layout)-{'environment'} != {'version','name','width','height','objects','gate_order'}:
            raise ValueError('地图包含不支持的字段')
        if 'environment' in layout and layout['environment']!='open_field':
            raise ValueError('地图 environment 只支持 open_field，白道地图请省略此字段')
        objects = layout['objects']
        if not isinstance(objects, list):
            raise ValueError('地图元素应为数组')
        for obj in objects:
            element_kind = obj.get('type') if isinstance(obj, dict) else None
            if (not isinstance(element_kind, str) or element_kind not in SPECS
                    or set(obj) != {'id','type','x','y',*SPECS[element_kind]}):
                raise ValueError('地图元素包含不支持的类型或字段')
        record = dict(schema=SCHEMA, id=identifier, name=name.strip(), kind='map', map=validate_map(layout))
        if 'editor_html' in data:
            html = data['editor_html']
            if not isinstance(html, str) or not html.strip() or len(html.encode('utf-8')) > MAX_DATA_BYTES:
                raise ValueError('插件编辑器须为不超过 64 KB 的 HTML')
            record['editor_html'] = html
        return record
    if kind == 'track':
        if set(data) != {'schema', 'id', 'name', 'kind', 'track'}:
            raise ValueError('赛道插件应包含 schema、id、name、kind 和 track')
        return dict(schema=SCHEMA, id=identifier, name=name.strip(), kind='track', track=_validate_track(data['track']))
    if kind == 'code':
        return _code_record(data)
    raise ValueError("插件 kind 应为 'map'、'track' 或 'code'")


def _safe_parts(entry_name):
    name = entry_name.replace('\\', '/')
    if name.startswith('/') or (len(name) > 1 and name[1] == ':'):
        raise ValueError('插件包内含有不安全的路径')
    parts = [part for part in name.split('/') if part not in ('', '.')]
    devices = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(10)), *(f'LPT{i}' for i in range(10))}
    if any(part == '..' or any(char in part for char in ':<>"|?*\x00')
           or part != part.rstrip(' .') or part.split('.')[0].upper() in devices for part in parts):
        raise ValueError('插件包内含有不安全的路径')
    return parts


def _extract(raw, target):
    try:
        with ZipFile(io.BytesIO(raw) if isinstance(raw, (bytes, bytearray)) else raw) as archive:
            entries = archive.infolist()
            if MAX_ARCHIVE_ENTRIES and len(entries) > MAX_ARCHIVE_ENTRIES:
                raise ValueError('插件包内的文件太多')
            progress = stage('extract', sum(e.file_size for e in entries if not e.is_dir()))
            total = 0
            for entry in entries:
                parts = _safe_parts(entry.filename)
                if stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError('插件包不能包含符号链接')
                if not parts or entry.is_dir():
                    continue
                total += entry.file_size
                if MAX_EXTRACTED_BYTES and total > MAX_EXTRACTED_BYTES:
                    raise ValueError('插件包解压后过大')
                destination = target.joinpath(*parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, open(destination, 'wb') as output:
                    copy_stream(source, output, expected=entry.file_size, progress=progress)
    except (BadZipFile, NotImplementedError, RuntimeError, OSError, CompressionError) as exc:
        raise ValueError('无法读取插件 ZIP，请重新下载完整的包') from exc


def _track_path(root):
    matches = [path for path in root.rglob(TRACK_FILE) if path.is_file()]
    if not matches:
        return None
    return min(matches, key=lambda path: (len(path.relative_to(root).as_posix()), path.as_posix()))


def _read_track(path):
    if path.stat().st_size > MAX_TRACK_BYTES:
        raise ValueError(f'赛道描述不得超过 {MAX_TRACK_BYTES // 1048576} MB')
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('赛道描述应为 UTF-8 JSON') from exc


def _track_record(data):
    track = _validate_track(data)
    canonical = json.dumps([track['name'], track['width_m'], track['points']],
                           ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    identifier = 'track-' + hashlib.sha256(canonical).hexdigest()[:12]
    return manifest(dict(schema=SCHEMA, id=identifier, name=track['name'], kind='track', track=track))


def _declaration_path(root):
    matches = [path for path in root.rglob('gatecar-plugin.json') if path.is_file()]
    if not matches:
        return None
    return min(matches, key=lambda path: (len(path.relative_to(root).as_posix()), path.as_posix()))


def _read_declaration(path):
    if path.stat().st_size > MAX_DATA_BYTES:
        raise ValueError('插件清单不得超过 64 KB')
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('插件清单应为 UTF-8 JSON') from exc


def _parse_declaration(data):
    if not isinstance(data, dict):
        raise ValueError('插件清单应为 JSON 对象')
    if data.get('schema') == SCHEMA:
        return manifest(data)
    if data.get('schema') in CODE_SCHEMAS:
        return _code_record(data)
    format_id = data.get('format')
    if format_id == TRACK_FORMAT:
        return _track_record(data['data'] if isinstance(data.get('data'), dict) else data)
    if format_id in current_formats() and 'parser' in current_formats()[format_id]:
        payload = data['data'] if isinstance(data.get('data'), dict) else data
        try:
            track = current_formats()[format_id]['parser'](payload)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f'插件格式 {format_id} 解析失败：{exc}') from exc
        if not isinstance(track, dict):
            raise ValueError(f'插件格式 {format_id} 的解析器没有返回赛道对象')
        return _track_record(track)
    raise ValueError(f'插件声明中的格式没有注册解析器：{format_id}')


def _normalize_root(root):
    stage('verify')
    declaration = _declaration_path(root)
    track_path = _track_path(root)
    # An explicit package manifest owns its nested example/resource files.
    if track_path is not None and (declaration is None or
            len(track_path.relative_to(root).parts) < len(declaration.relative_to(root).parts)):
        return _track_record(_read_track(track_path))
    if declaration is not None:
        data = _read_declaration(declaration)
        if isinstance(data, dict) and data.get('schema') in CODE_SCHEMAS:
            return _code_record(data, declaration.parent)
        record = _parse_declaration(data)
        editor = declaration.with_name('map-editor.html')
        if record['kind'] == 'map' and editor.is_file():
            if editor.stat().st_size > MAX_DATA_BYTES:
                raise ValueError('插件编辑器不得超过 64 KB')
            record = manifest(dict(record, editor_html=editor.read_text(encoding='utf-8-sig')))
        return record
    raise ValueError('该仓库没有可识别的插件声明：需要 gatecar.scenario.v1 清单、gatecar-track.json，或 gatecar.plugin.v1 清单')


def _normalize_archive(raw):
    size = len(raw) if isinstance(raw, (bytes, bytearray)) else Path(raw).stat().st_size
    check_limit(size, MAX_ARCHIVE_BYTES, '插件 ZIP 大小')
    temporary = tempfile.TemporaryDirectory(prefix='gatecar-plugin-')
    try:
        root = Path(temporary.name)
        _extract(raw, root)
        record = _normalize_root(root)
        if record.get('kind') == 'code':
            declaration = _declaration_path(root)
            return _CodePackage(record, directory=declaration.parent, temporary=temporary)
        _cleanup_temporary(temporary)
        return record
    except BaseException:
        _cleanup_temporary(temporary)
        raise


def normalize_import(path):
    """Adapt a plugin package (path, ZIP bytes or declaration) to the host contract."""
    if isinstance(path, _CodePackage):
        return path
    if isinstance(path, dict):
        if 'format' not in path:
            if path.get('schema') in CODE_SCHEMAS:
                return _parse_declaration(path)
            return manifest(path)
        format_id = path['format']
        if 'archive_base64' not in path:
            if format_id in CODE_SCHEMAS:
                raise ValueError('代码插件请以 ZIP 包导入')
            return _track_record(path) if format_id == TRACK_FORMAT else _parse_declaration(path)
        if format_id not in current_formats() and format_id not in (ARCHIVE_FORMAT, *CODE_SCHEMAS):
            raise ValueError(f'插件包格式没有可用的解析器：{format_id}')
        if set(path) != {'format', 'archive_base64'}:
            raise ValueError('ZIP 请求只接受 format 和 archive_base64 字段')
        encoded = path['archive_base64']
        if not isinstance(encoded, str):
            raise ValueError('插件包的 Base64 数据应为字符串')
        check_limit(len(encoded), MAX_PLUGIN_BYTES, '插件 Base64 数据大小')
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError('插件包的 Base64 数据无效') from exc
        return _normalize_archive(raw)
    if isinstance(path, (bytes, bytearray)):
        return _normalize_archive(bytes(path))
    source = Path(path)
    if source.is_dir():
        temporary = tempfile.TemporaryDirectory(prefix='gatecar-local-plugin-')
        try:
            root = Path(temporary.name)
            copy_directory(source, root, maximum=MAX_EXTRACTED_BYTES, entries=MAX_ARCHIVE_ENTRIES,
                           progress=stage('local'))
            record = _normalize_root(root)
            if record.get('kind') == 'code':
                return _CodePackage(record, directory=_declaration_path(root).parent, temporary=temporary)
            _cleanup_temporary(temporary)
            return record
        except BaseException:
            _cleanup_temporary(temporary)
            raise
    if not source.is_file():
        raise ValueError('找不到插件包文件')
    if source.suffix.lower() == '.json':
        data = _read_track(source) if source.name == TRACK_FILE else _read_declaration(source)
        return _parse_declaration(data)
    return _normalize_archive(source)


def _archive_bytes(data):
    if isinstance(data, dict):
        if 'archive_base64' not in data:
            return None
        encoded = data['archive_base64']
        if not isinstance(encoded, str):
            raise ValueError('插件包的 Base64 数据应为字符串')
        check_limit(len(encoded), MAX_PLUGIN_BYTES, '插件 Base64 数据大小')
        try:
            return base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError('插件包的 Base64 数据无效') from exc
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    source = Path(data)
    if source.is_file() and source.suffix.lower() != '.json':
        return source
    return None


def _install_code(data, plugins_dir, identifier):
    """Move a validated code plugin package into plugins/<id> atomically."""
    plugins_dir = Path(plugins_dir)
    plugins_dir.mkdir(parents=True, exist_ok=True)
    target = plugins_dir / identifier
    if target.exists():
        raise ValueError(f'已安装同名插件：{identifier}')
    if getattr(data, 'prepared', False):
        Path(data.directory).rename(target)
        return
    temporary = Path(tempfile.mkdtemp(prefix=identifier + '.tmp-', dir=plugins_dir))
    try:
        raw = getattr(data, 'archive', None)
        if raw is None:
            raw = _archive_bytes(data)
        if raw is not None:
            size = len(raw) if isinstance(raw, (bytes, bytearray)) else Path(raw).stat().st_size
            check_limit(size, MAX_ARCHIVE_BYTES, '插件 ZIP 大小')
            _extract(raw, temporary)
        elif getattr(data, 'directory', None) is not None:
            shutil.copytree(Path(data.directory), temporary, dirs_exist_ok=True)
        elif isinstance(data, (str, Path)):
            source = Path(data)
            if not source.is_dir():
                raise ValueError('代码插件请以 ZIP 包导入')
            shutil.copytree(source, temporary, dirs_exist_ok=True)
        else:
            raise ValueError('代码插件请以 ZIP 包导入')
        declaration = _declaration_path(temporary)
        if declaration is None:
            raise ValueError(f'插件包内没有 {CODE_MANIFEST}')
        record = _code_record(_read_declaration(declaration), declaration.parent)
        if record['id'] != identifier:
            raise ValueError('插件包内的清单与导入的插件不一致')
        try:
            declaration.parent.rename(target)
        except OSError as exc:
            if target.exists():
                raise ValueError(f'已安装同名插件：{identifier}') from exc
            raise
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


class PluginLibrary:
    def __init__(self, path=LIBRARY, plugin_root=None):
        self.path = path
        self.plugin_root = Path(plugin_root) if plugin_root is not None else PLUGIN_ROOT
        self.installed = {}
        self.warning = None
        try:
            records = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(records, list):
                raise ValueError('插件库格式无效')
            installed = {}
            for record in records:
                plugin = manifest(record)
                identifier = plugin['id']
                if identifier in installed:
                    raise ValueError('插件库中有重复 ID')
                installed[identifier] = plugin
            self.installed = installed
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self.warning = '本地插件库读取失败。原插件库文件已保留。'

    def _save(self, installed):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(list(installed.values()), ensure_ascii=False), encoding='utf-8')
        temporary.replace(self.path)

    def _commit_records(self, installed, on_commit=None):
        """Keep the old registry until related install metadata commits too."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='gatecar-registry-', dir=self.path.parent))
        backup = staging / 'library.json'
        existed = self.path.exists()
        preserve = False
        try:
            if existed:shutil.copyfile(self.path, backup)
            try:
                self._save(installed)
                if on_commit:on_commit()
            except Exception:
                try:
                    if existed:backup.replace(self.path)
                    else:self.path.unlink(missing_ok=True)
                except OSError as recovery_error:
                    preserve = True
                    raise RuntimeError(f'插件记录恢复失败，备份保留在 {staging}') from recovery_error
                raise
        finally:
            if not preserve:shutil.rmtree(staging, ignore_errors=True)

    @contextmanager
    def prepare(self, data):
        """Do package copying before taking the server's simulation lock."""
        item = normalize_import(data)
        try:
            if item['kind'] != 'code':
                yield item
                return
            if not getattr(item, 'directory', None):
                raise ValueError('代码插件请以 ZIP 包或本机目录导入')
            self.plugin_root.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='gatecar-install-', dir=self.plugin_root.parent,
                                             ignore_cleanup_errors=True) as temporary:
                directory = Path(temporary) / 'package'
                # Only count the private, already inspected snapshot.
                size = sum(p.stat().st_size for p in Path(item.directory).rglob('*') if p.is_file())
                copy_directory(item.directory, directory, progress=stage('install', size),
                               maximum=MAX_EXTRACTED_BYTES, entries=MAX_ARCHIVE_ENTRIES)
                # Validate the actual staged copy that is going to be renamed.
                record = _code_record(_read_declaration(directory / CODE_MANIFEST), directory)
                if record != item:
                    raise ValueError('插件暂存副本与检查内容不一致')
                yield _CodePackage(record, directory=directory, prepared=True)
        finally:
            if item is not data and isinstance(item, _CodePackage):item.close()

    def list(self):
        return [dict(id=item['id'], name=item['name'], kind=item['kind']) for item in self.installed.values()]

    def get(self, identifier):
        item = self.installed.get(identifier)
        if item is None:
            raise ValueError('未找到该插件')
        return item

    def install(self, data, *, allow_identical=False, on_commit=None):
        if self.warning:
            raise ValueError(self.warning)
        item = normalize_import(data)
        identifier = item['id']
        if identifier in self.installed:
            if item['kind'] == 'code':
                raise ValueError(f'已安装同名插件：{identifier}')
            previous = self.installed[identifier]
            if allow_identical and previous == {key: value for key, value in item.items() if key != 'editor_html'} and 'editor_html' in item:
                updated = {**self.installed, identifier: dict(item)}
                self._commit_records(updated, on_commit)
                self.installed = updated
                return dict(id=identifier, name=item['name'], kind=item['kind'])
            if allow_identical and previous == item:
                if on_commit:self._commit_records(self.installed, on_commit)
                return dict(id=identifier, name=item['name'], kind=item['kind'])
            raise ValueError('此插件 ID 已存在，请使用其他 ID')
        if MAX_INSTALLED and len(self.installed) >= MAX_INSTALLED:
            raise ValueError('本地插件数量已达上限')
        updated = {**self.installed, identifier: dict(item)}
        if item['kind'] == 'code':
            self.plugin_root.mkdir(parents=True, exist_ok=True)
            target = self.plugin_root / identifier
            if target.exists():raise ValueError(f'已安装同名插件：{identifier}')
            # No failed metadata write may leave a discoverable code directory.
            with tempfile.TemporaryDirectory(prefix='gatecar-new-', dir=self.plugin_root.parent,
                                             ignore_cleanup_errors=True) as temporary:
                staged = Path(temporary) / 'plugins'
                _install_code(item, staged, identifier)
                def commit():
                    if on_commit:on_commit()
                    (staged / identifier).rename(target)
                self._commit_records(updated, commit)
        else:
            self._commit_records(updated, on_commit)
        self.installed = updated
        return dict(id=identifier, name=item['name'], kind=item['kind'])

    def replace(self, data, *, on_commit=None):
        item = normalize_import(data)
        identifier = item['id']
        previous = self.installed.get(identifier)
        if previous is None:
            return self.install(data, on_commit=on_commit)
        if previous['kind'] != item['kind']:
            raise ValueError('更新不能改变插件类型')
        if item['kind'] != 'code':
            updated = {**self.installed, identifier: dict(item)}
            self._commit_records(updated, on_commit)
            self.installed = updated
            return dict(id=identifier, name=item['name'], kind=item['kind'])
        self.plugin_root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='gatecar-update-', dir=self.plugin_root.parent))
        preserve = False
        try:
            _install_code(item, staging / 'new', identifier)
            target = self.plugin_root / identifier
            backup = staging / 'old'
            moved = target.exists()
            if moved:
                target.rename(backup)
            try:
                (staging / 'new' / identifier).rename(target)
                updated = {**self.installed, identifier: dict(item)}
                self._commit_records(updated, on_commit)
            except Exception:
                try:
                    if target.exists():target.rename(staging / 'failed-new')
                    if moved:backup.rename(target)
                except OSError as recovery_error:
                    preserve = True
                    raise RuntimeError(f'插件恢复失败，旧版本备份保留在 {backup}') from recovery_error
                raise
            self.installed = updated
        finally:
            if not preserve:shutil.rmtree(staging, ignore_errors=True)
        return dict(id=identifier, name=item['name'], kind=item['kind'])

    def remove(self, identifier):
        item = self.installed.get(identifier)
        if item is None:
            raise ValueError('未安装该插件')
        if item['kind'] == 'code':
            return item
        updated = {key: value for key, value in self.installed.items() if key != identifier}
        self._save(updated)
        self.installed = updated
        return dict(id=identifier, name=item['name'], kind=item['kind'])

    def forget(self, identifier):
        """Drop a code plugin record once its directory has been removed."""
        item = self.installed.get(identifier)
        if item is None:
            raise ValueError('未安装该插件')
        if item['kind'] != 'code':
            raise ValueError('该插件不是代码插件')
        updated = {key: value for key, value in self.installed.items() if key != identifier}
        self._save(updated)
        self.installed = updated
        return dict(id=identifier, name=item['name'])
