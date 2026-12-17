"""Repository download and deterministic plugin-package inspection."""
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from .scenario_plugins import ARCHIVE_FORMAT, MAX_ARCHIVE_BYTES, SCHEMA, TRACK_FORMAT, normalize_import
from .plugin_progress import stage
from .plugin_storage import check_limit, copy_stream, temporary_directory

AI_PREFIX = '/api/plugin-assistant/v1'
GITHUB_OWNER = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}')
GITHUB_REPO = re.compile(r'[A-Za-z0-9_.-]{1,100}')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = build_opener(NoRedirect())

def github_archive_url(value):
    if not isinstance(value,str) or len(value)>300:
        raise ValueError('请粘贴 GitHub 公开仓库首页链接')
    parsed = urlsplit(value.strip())
    parts = parsed.path.strip('/').split('/')
    if (parsed.scheme != 'https' or parsed.netloc.lower() != 'github.com'
            or parsed.query or parsed.fragment or len(parts) != 2):
        raise ValueError('请使用 https://github.com/账号/仓库 格式的公开仓库首页链接')
    owner, repo = parts
    if repo.endswith('.git'):
        repo = repo[:-4]
    if not GITHUB_OWNER.fullmatch(owner) or not GITHUB_REPO.fullmatch(repo) or repo in {'.','..'}:
        raise ValueError('GitHub 仓库地址无效')
    return f'https://codeload.github.com/{owner}/{repo}/zip/HEAD'


def download_plugin(value, commit=None):
    archive_url = github_archive_url(value)
    if commit is not None:
        if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise ValueError('GitHub 提交号无效')
        archive_url = archive_url.removesuffix('HEAD') + commit
    request = Request(archive_url, headers={'User-Agent':'GateCar-Simulator'})
    try:
        stage('connect')
        with temporary_directory(prefix='gatecar-download-') as temporary:
            package = Path(temporary) / 'plugin.zip'
            with opener.open(request, timeout=60) as response, package.open('wb') as output:
                length = response.headers.get('Content-Length')
                expected = int(length) if length is not None else None
                if expected is not None:
                    if expected < 0:
                        raise ValueError('插件下载大小无效')
                    check_limit(expected, MAX_ARCHIVE_BYTES, '插件 ZIP 大小')
                copy_stream(response, output, maximum=MAX_ARCHIVE_BYTES, expected=expected,
                            progress=stage('download', expected))
            return normalize_import(package)
    except HTTPError as exc:
        code = exc.code
        exc.close()
        if code in (403,404):
            raise ValueError('GitHub 仓库无法公开下载，请核对链接和仓库可见性') from None
        raise ValueError(f'GitHub 下载失败（HTTP {code}）') from None
    except (URLError, OSError):
        raise ValueError('无法连接 GitHub 下载插件') from None


def inspect(data):
    if not isinstance(data, dict) or set(data) != {'github_url'}:
        raise ValueError('检查插件只接受 github_url')
    item = normalize_import(download_plugin(data['github_url']))
    return dict(id=item['id'], name=item['name'], kind=item['kind']), item
