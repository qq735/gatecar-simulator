"""Catalogs and pinned installation records for the desktop plugin market."""
import json
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request

from .paths import BUILD_ROOT
from .plugin_assistant import download_plugin, github_archive_url, opener
from .plugin_delta import reconstruct
from .plugin_host import HOST_VERSION, _version_satisfies
from .capabilities import validate_requirements
from .scenario_plugins import IDENTIFIER, normalize_import

PREFIX = '/api/plugin-market/v1'
COMMIT = re.compile(r'[0-9a-f]{40}')
VERSION = re.compile(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)')


def source_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 500:
        raise ValueError('请输入 GitHub Raw 索引地址')
    url = urlsplit(value)
    if (url.scheme, url.netloc) != ('https', 'raw.githubusercontent.com') or url.query or url.fragment:
        raise ValueError('索引须使用 HTTPS GitHub Raw 地址')
    if not re.fullmatch(r'/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.json', url.path):
        raise ValueError('索引必须指向 JSON 文件')
    if '..' in url.path.split('/'):
        raise ValueError('索引路径无效')
    return value


def read_index(value):
    url = source_url(value)
    try:
        with opener.open(Request(url, headers={'User-Agent': 'GateCar-Simulator'}), timeout=15) as response:
            raw = response.read(524289)
    except (URLError, OSError) as error:
        raise ValueError('无法下载索引') from error
    if len(raw) > 524288:
        raise ValueError('索引超过 512 KB')
    return validate_index(json.loads(raw))


def validate_index(data):
    if not isinstance(data, dict) or data.get('schema') != 'gatecar.market.v1':
        raise ValueError('索引须声明 gatecar.market.v1')
    title, plugins = data.get('title'), data.get('plugins')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80 or not isinstance(plugins, list) or len(plugins) > 100:
        raise ValueError('索引标题或插件列表无效')
    results = {}
    for row in plugins:
        if not isinstance(row, dict):
            raise ValueError('索引插件条目必须是对象')
        identifier, name, kind = (row.get(key) for key in ('id', 'name', 'kind'))
        versions = row.get('versions')
        if (not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier) or identifier in results
                or not isinstance(name, str) or not 1 <= len(name.strip()) <= 60
                or kind not in ('map', 'track', 'code') or not isinstance(versions, list) or not 1 <= len(versions) <= 20):
            raise ValueError('索引插件标识、类型或版本列表无效')
        metadata = {}
        engines=row.get('engines',[])
        validate_requirements({'engines':engines})
        if engines:metadata['engines']=list(engines)
        for field, limit in [('description', 2000), ('author', 100), ('category', 40)]:
            value = row.get(field, '')
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f'{identifier} 的 {field} 无效')
            metadata[field] = value
        entries = {}
        for version in versions:
            if not isinstance(version, dict):
                raise ValueError('索引版本条目必须是对象')
            tag, commit, repo = (version.get(key) for key in ('version', 'commit', 'github_url'))
            required = version.get('requires_host', '>=1.0')
            if (not isinstance(tag, str) or len(tag) > 30 or not VERSION.fullmatch(tag) or tag in entries
                    or not isinstance(commit, str) or not COMMIT.fullmatch(commit)
                    or not isinstance(required, str) or not required):
                raise ValueError(f'{identifier} 的版本、提交或兼容范围无效')
            github_archive_url(repo)
            compatible = _version_satisfies(HOST_VERSION, required)
            entries[tag] = dict(version=tag, commit=commit, github_url=repo, requires_host=required, compatible=compatible)
        ordered = sorted(entries.values(), key=lambda v: tuple(map(int, v['version'].split('.'))), reverse=True)
        results[identifier] = dict(id=identifier, name=name.strip(), kind=kind, versions=ordered, **metadata)
    return dict(title=title.strip(), plugins=list(results.values()))


def inspect_offer(offer, installed=None):
    if not _version_satisfies(HOST_VERSION, offer.get('requires_host', '>=1.0')):
        raise ValueError('该插件版本与当前本体不兼容')
    item = reconstruct(offer, installed)
    if item is None:
        item = normalize_import(download_plugin(offer['github_url'], offer['commit']))
        if installed is not None and hasattr(item, 'directory'):
            item.transfer = dict(mode='full')
    try:
        return _check_offer(offer, item)
    except BaseException:
        if hasattr(item, 'close'):
            item.close()
        raise


def _check_offer(offer, item):
    if item['id'] != offer['id'] or item['kind'] != offer['kind']:
        raise ValueError('安装包的 ID 或类型与市场索引不一致')
    if item['kind'] == 'code':
        if item['plugin']['version'] != offer['version']:
            raise ValueError('代码插件清单版本与市场索引不一致')
        required = item['plugin'].get('requires', {}).get('host')
        if required and not _version_satisfies(HOST_VERSION, required):
            raise ValueError('安装包要求更高或不同版本的本体')
    return item


class MarketSettings:
    def __init__(self, path=None):
        self.path = path or BUILD_ROOT / 'market-v1.json'

    def load(self):
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(saved,dict):raise ValueError('插件市场设置格式无效')
            return {'sources':[], 'receipts':{}, 'favorites':[], **saved}
        except FileNotFoundError:
            return dict(sources=[], receipts={})

    def save(self, value):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        temporary.replace(self.path)

    @contextmanager
    def transaction(self, value):
        """Restore a receipt file if the library or final directory move fails."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix='gatecar-market-', dir=self.path.parent))
        backup = temporary / 'market.json'
        existed = self.path.exists()
        preserve = False
        try:
            if existed:shutil.copyfile(self.path,backup)
            try:
                yield lambda: self.save(value)
            except Exception:
                try:
                    if existed:backup.replace(self.path)
                    else:self.path.unlink(missing_ok=True)
                except OSError as recovery_error:
                    preserve = True
                    raise RuntimeError(f'市场记录恢复失败，备份保留在 {backup}') from recovery_error
                raise
        finally:
            if not preserve:shutil.rmtree(temporary,ignore_errors=True)
