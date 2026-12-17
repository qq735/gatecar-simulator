"""Installation policy and bounded-memory I/O, independent of plugin schemas."""
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

CHUNK_BYTES = 1024 * 1024


def cleanup_temporary(temporary):
    """Best-effort I/O staging cleanup never overrides an operation's result."""
    try:
        temporary.cleanup()
    except OSError as error:
        print(f'[gatecar] 插件检查暂存未能清理：{error}',file=sys.stderr)


@contextmanager
def temporary_directory(*, prefix, dir=None):
    temporary = tempfile.TemporaryDirectory(prefix=prefix, dir=dir)
    try:
        yield Path(temporary.name)
    finally:
        cleanup_temporary(temporary)


def configured_limit(name, default=0):
    """Zero means no application quota; storage errors still stop installation."""
    value = os.environ.get('GATECAR_PLUGIN_' + name, str(default))
    try:
        result = int(value)
    except ValueError as exc:
        raise ValueError(f'GATECAR_PLUGIN_{name} 必须为非负整数') from exc
    if result < 0:
        raise ValueError(f'GATECAR_PLUGIN_{name} 必须为非负整数')
    return result


MAX_ARCHIVE_BYTES = configured_limit('MAX_ARCHIVE_BYTES')
MAX_EXTRACTED_BYTES = configured_limit('MAX_EXTRACTED_BYTES')
MAX_ARCHIVE_ENTRIES = configured_limit('MAX_ARCHIVE_ENTRIES')
MAX_INSTALLED = configured_limit('MAX_INSTALLED')
# The compatible JSON endpoint holds a body in memory; large packages use disk I/O.
MAX_LEGACY_REQUEST_BYTES = configured_limit('MAX_LEGACY_REQUEST_BYTES', 64 * 1024 * 1024)


def check_limit(value, maximum, label):
    if maximum and value > maximum:
        raise ValueError(f'{label}超过本机配置上限（{maximum}）')


def copy_stream(source, destination, *, maximum=0, expected=None, progress=None):
    """Copy in chunks; an HTTP body must end at its declared Content-Length."""
    total = 0
    while expected is None or total < expected:
        count = CHUNK_BYTES if expected is None else min(CHUNK_BYTES, expected - total)
        chunk = source.read(count)
        if not chunk:
            if expected is not None and total != expected:
                raise ValueError('插件包传输不完整，请重新导入')
            break
        total += len(chunk)
        check_limit(total, maximum, '插件数据大小')
        destination.write(chunk)
        if progress is not None:
            progress(len(chunk))
    return total


def copy_directory(source, target, *, maximum=0, entries=0, progress=None):
    """Snapshot regular files only; never traverse links or Windows junctions."""
    source, target = Path(source).resolve(), Path(target).resolve()
    if target == source or source in target.parents:
        raise ValueError('插件暂存目录不能位于源目录内')
    total = count = 0
    def fail(error):
        raise error

    for current, directories, files in os.walk(source, followlinks=False, onerror=fail):
        for name in directories + files:
            path = Path(current) / name
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                raise ValueError('本地插件目录不能包含符号链接或目录联接')
        destination = target / Path(current).relative_to(source)
        destination.mkdir(parents=True, exist_ok=True)
        for name in files:
            path = Path(current) / name
            if not path.is_file():
                raise ValueError('本地插件目录只能包含普通文件')
            count += 1
            check_limit(count, entries, '插件文件数量')
            with path.open('rb') as reader, (destination / name).open('wb') as writer:
                total += copy_stream(reader, writer, progress=progress,
                                     maximum=max(1, maximum - total) if maximum else 0)
            check_limit(total, maximum, '插件解压后大小')
    return total
