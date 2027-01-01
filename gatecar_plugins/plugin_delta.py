"""Reconstruct a private review from a pinned GitHub tree and an installed package.

Only the remote tree chooses names. Local bytes never leave the computer. Every
result must match the Git blob from the pinned tree before manifest validation.
"""
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase
from hashlib import sha1
from http.client import HTTPException
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import stat
from struct import error as StructError
import tempfile
from threading import Lock
from urllib.parse import quote
from urllib.request import Request
from zipfile import BadZipFile, ZipFile

from .plugin_assistant import github_archive_url, opener
from .plugin_progress import stage
from .plugin_storage import CHUNK_BYTES, cleanup_temporary
from .scenario_plugins import (MAX_ARCHIVE_BYTES, MAX_ARCHIVE_ENTRIES, MAX_EXTRACTED_BYTES,
                               CODE_MANIFEST, _CodePackage, _normalize_root, _safe_parts)

# These budgets only affect the optimization. Larger/other packages still use
# the standard archive path and its configured installation limits.
TREE_BUDGET = 4 * 1024 * 1024
MAX_CHANGED = 180
SUFFIX = 65557
RANGE_MIN = 1024 * 1024
FALLBACK = (OSError, ValueError, HTTPException, BadZipFile, EOFError, OverflowError, StructError)


def _require(condition):
    if not condition:
        raise ValueError('增量条件不满足，改用固定提交的完整包')


def _oid(file, size):
    digest = sha1(('blob %d\0' % size).encode('ascii'), usedforsecurity=False)
    with file.open('rb') as stream:
        while block := stream.read(CHUNK_BYTES):
            digest.update(block)
    return digest.hexdigest()


def _local(root, name):
    """Never follow a link/junction from the installed tree."""
    path = root
    try:
        for component in name.split('/'):
            path = path / component
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                return None
        if stat.S_ISREG(info.st_mode) and path.resolve().is_relative_to(root):
            return path
    except OSError:
        pass
    return None


def _exported(blobs, attrs):
    """Support simple export-ignore patterns, falling back on complex archives."""
    rules = []
    for line in attrs.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        fields = line.split()
        _require(len(fields) >= 2 and not line.startswith(('[attr]', '!', '"')))
        pattern = fields[0].removeprefix('/')
        anchored = '/' in fields[0]
        for flag in fields[1:]:
            if flag in ('export-ignore', '-export-ignore', '!export-ignore'):
                _require(re.fullmatch(r'[\w./*-]+', pattern) and '**' not in pattern and not pattern.endswith('/'))
                rules.append((pattern, anchored, flag == 'export-ignore'))
            else:
                _require(flag in ('binary', 'text', '-text', 'text=auto', 'eol=lf', '-diff', '-merge'))
    def excluded(name):
        parts = name.split('/')
        for i, part in enumerate(parts):
            ignored = False
            for pattern, anchored, value in rules:
                match = fnmatchcase(part, pattern) if not anchored else (
                    i == pattern.count('/') and all(fnmatchcase(p, rule)
                        for p, rule in zip(parts, pattern.split('/'))))
                if match:
                    ignored = value
            if ignored:
                return True
        return False
    return {name: entry for name, entry in blobs.items() if not excluded(name)}


def _blobs(data):
    _require(isinstance(data, dict) and data.get('truncated') is False and isinstance(data.get('tree'), list))
    blobs = {}
    folded = set()
    for item in data['tree']:
        _require(isinstance(item, dict))
        path = item.get('path')
        _require(isinstance(path, str) and 0 < len(path) <= 500)
        parts = _safe_parts(path)
        _require(path == '/'.join(parts) and path.casefold() not in folded and
                 not any(p.casefold() == '.git' for p in parts) and not any(ord(c) < 32 for c in path))
        folded.add(path.casefold())
        if item.get('type') == 'tree':
            continue
        _require(item.get('type') == 'blob' and item.get('mode') in ('100644', '100755'))
        _require(isinstance(item.get('sha'), str) and re.fullmatch('[0-9a-f]{40}', item['sha']))
        _require(type(item.get('size')) is int and 0 <= item['size'] <= 1024**3)
        _require('/.gitattributes' not in path)
        blobs[path] = item
    _require(CODE_MANIFEST in blobs)
    return blobs


def _entries(archive, shift=0):
    # A suffix-only buffer has negative local header offsets. Translate them
    # back to file offsets. No nested entry is extracted or decompressed.
    infos = archive.infolist()
    _require(0 < len(infos) <= 8192 and infos[0].header_offset + shift == 0)
    end = archive.start_dir + shift
    out = {}
    for i, entry in enumerate(infos):
        start = entry.header_offset + shift
        stop = infos[i+1].header_offset + shift if i+1 < len(infos) else end
        _require(0 <= start < stop <= end and entry.filename not in out)
        sig = (entry.CRC, entry.file_size, entry.compress_size, entry.compress_type,
               entry.flag_bits, entry.date_time, stop-start)
        out[entry.filename] = (sig, start, stop)
    return out, end


class Transfer:
    def __init__(self, repo, commit):
        _require(isinstance(commit, str) and re.fullmatch('[a-f0-9]{40}', commit))
        slug = github_archive_url(repo).split('/')[3:5]
        self.raw = 'https://raw.githubusercontent.com/' + '/'.join(slug) + '/' + commit + '/'
        self.tree = 'https://api.github.com/repos/' + '/'.join(slug) + '/git/trees/' + commit + '?recursive=1'
        self.lock = Lock()
        self.downloaded = self.reused = self.files = self.partial = 0
        self.progress = None

    def receive(self, url, sink, limit, interval=None):
        headers = {'User-Agent': 'GateCar-Simulator', 'Accept-Encoding': 'identity'}
        if interval is not None:
            start, end, size = interval
            _require(0 <= start < end <= size)
            headers['Range'] = f'bytes={start}-{end - 1}'
        with opener.open(Request(url, headers=headers), timeout=15) as response:
            if interval is not None:
                _require(response.status == 206 and response.headers.get('Content-Range') ==
                         f'bytes {start}-{end-1}/{size}')
            else:
                _require(response.status == 200)
            _require(response.headers.get('Content-Encoding', 'identity') == 'identity')
            expected = response.headers.get('Content-Length')
            if expected is not None:
                _require(0 <= int(expected) <= limit)
            count = 0
            while block := response.read(min(CHUNK_BYTES, limit-count+1)):
                count += len(block)
                _require(count <= limit)
                sink.write(block)
                with self.lock:
                    self.downloaded += len(block)
            if expected is not None:
                _require(count == int(expected))
            if interval is not None:
                _require(count == end-start)
            return count

    def bytes(self, url, limit, interval=None):
        stream = BytesIO()
        self.receive(url, stream, limit, interval)
        return stream.getvalue()

    def locations(self):
        stage('deltaIndex')
        blobs = _blobs(json.loads(self.bytes(self.tree, TREE_BUDGET)))
        attrs = ''
        if '.gitattributes' in blobs:
            entry = blobs['.gitattributes']
            _require(entry['size'] <= 65536)
            body = self.bytes(self.raw + '.gitattributes', entry['size'])
            _require(sha1(b'blob %d\0' % len(body) + body, usedforsecurity=False).hexdigest() == entry['sha'])
            attrs = body.decode('utf-8-sig')
        files = _exported(blobs, attrs)
        _require(CODE_MANIFEST in files and len(files) <= min(6000, MAX_ARCHIVE_ENTRIES or 6000))
        total = sum(row['size'] for row in files.values())
        _require(0 < total <= min(2*1024**3, MAX_EXTRACTED_BYTES or 2*1024**3))
        self.progress = stage('delta', total)
        return files

    def patch_zip(self, old, target, url, size):
        offset = size - SUFFIX
        tail = self.bytes(url, SUFFIX, (offset, size, size))
        with ZipFile(BytesIO(tail)) as z:
            entries, directory = _entries(z, offset)
        _require(offset <= directory < size)
        with ZipFile(old) as z:
            base, _ = _entries(z)
        # Reuse only identical local file records. Adjacent changes share one
        # range request. The final blob check covers headers and compressed data.
        chunks = []
        reused = 0
        for name, (sig, start, stop) in entries.items():
            previous = base.get(name)
            source = previous[1] if previous and previous[0] == sig else None
            length = stop-start
            if source is not None:
                reused += length
            if source is None and chunks and chunks[-1][0] is None:
                chunks[-1][2] = stop
            elif (source is not None and chunks and chunks[-1][0] is not None
                  and chunks[-1][0]+chunks[-1][2]-chunks[-1][1] == source):
                chunks[-1][2] = stop
            else:
                chunks.append([source, start, stop])
        _require(reused > SUFFIX and sum(c[0] is None for c in chunks) <= 12)
        with old.open('rb') as local, target.open('wb') as dst:
            for source, start, end in chunks:
                if source is None:
                    self.receive(url, dst, end-start, (start, end, size))
                else:
                    local.seek(source)
                    left = end-start
                    while left:
                        block = local.read(min(CHUNK_BYTES, left))
                        _require(block)
                        dst.write(block)
                        left -= len(block)
            dst.write(tail[directory-offset:])
        return reused

    def fetch(self, task):
        name, entry, old, target = task
        size = entry['size']
        url = self.raw + quote(name, safe='/')
        reused = 0
        if old is not None and name.lower().endswith('.zip') and size > RANGE_MIN:
            try:
                saved = self.patch_zip(old, target, url, size)
                if target.stat().st_size == size and _oid(target, size) == entry['sha']:
                    reused = saved
            except FALLBACK:
                pass
        if not reused:
            with target.open('wb') as output:
                _require(self.receive(url, output, size) == size)
            _require(_oid(target, size) == entry['sha'])
        self.finished(size, reused)

    def finished(self, size, reused):
        with self.lock:
            self.reused += reused
            self.files += int(size == reused)
            self.partial += int(0 < reused < size)
            if self.progress:
                self.progress(size)

    def build(self, source, destination):
        files = self.locations()
        tasks = []
        for name, entry in files.items():
            old = _local(source, name)
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            size = entry['size']
            if old is not None and old.stat().st_size == size:
                shutil.copyfile(old, target)
                if _oid(target, size) == entry['sha']:
                    self.finished(size, size)
                    continue
            tasks.append((name, entry, old, target))
        _require(len(tasks) <= MAX_CHANGED)
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix='market-delta') as pool:
            for _ in pool.map(self.fetch, tasks):
                pass
        return dict(mode='incremental', downloaded=self.downloaded, reused=self.reused,
                    files=self.files, partial=self.partial, total=len(files))


def reconstruct(offer, source):
    """A failed optimization cannot install or alter any current plugin."""
    if MAX_ARCHIVE_BYTES or source is None or offer.get('kind') != 'code':
        return None
    temporary = None
    try:
        source = Path(source)
        if (not source.is_dir() or source.is_symlink() or getattr(source, 'is_junction', lambda: False)()
                or source.name != offer['id']):
            return None
        source = source.resolve()
        temporary = tempfile.TemporaryDirectory(prefix='gatecar-delta-')
        root = Path(temporary.name)
        transfer = Transfer(offer['github_url'], offer['commit']).build(source, root)
        record = _normalize_root(root)
        _require(record.get('kind') == 'code')
        item = _CodePackage(record, directory=root, temporary=temporary)
        item.transfer = transfer
        temporary = None
        return item
    except FALLBACK:
        return None
    finally:
        if temporary is not None:
            cleanup_temporary(temporary)
