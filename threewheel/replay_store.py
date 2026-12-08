"""Bounded local run recordings and encoder/gyro dead-reckoning estimates.

Replay files are ordinary JSON/JSONL plus opaque frame bytes under build/replays.
Only one ReplayStore instance should own a directory in a running application;
all runs from that instance share its thread lock. No vehicle commands are sent.
"""
from datetime import datetime, timezone
from pathlib import Path
import copy
import json
import math
import os
import re
import shutil
import threading
import time
import uuid


ROOT = Path(__file__).resolve().parent
RUN_ID = re.compile(r'[0-9a-f]{32}')
MAX_JSON_BYTES = 16_384
MAX_FRAME_BYTES = 4 * 1024 * 1024
MAX_PIXELS = 1920 * 1080


def _number(value, name='数值'):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + '必须是有限数值。')
    return float(value)


def _timestamp(value):
    result = _number(value, 'time_s')
    if result < 0:
        raise ValueError('time_s 不能为负数。')
    return result


def _json_bytes(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError('记录数据必须能保存为有限值 JSON。') from exc


def _json_dict(value, name):
    if value is None:
        return {}
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(name + '必须是字典。')
    data = _json_bytes(value)
    if len(data) > MAX_JSON_BYTES:
        raise ValueError(name + '超过 16 KB。')
    return json.loads(data)


def _pose(value):
    if value is None:
        return None
    keys = ('x_m', 'y_m', 'yaw_deg')
    if isinstance(value, dict):
        if not all(key in value for key in keys):
            raise ValueError('位姿需要 x_m、y_m、yaw_deg。')
        values = [value[key] for key in keys]
    elif isinstance(value, (list, tuple)) and len(value) == 3:
        values = value
    else:
        raise ValueError('位姿需要三项列表或位姿字典。')
    return {key: _number(item, key) for key, item in zip(keys, values)}


def _read_jsonl(path):
    if not path.is_file():
        return []
    result = []
    with path.open('rb') as stream:
        for line in stream:
            # A process can stop halfway through its final write. Never parse
            # that fragment as a complete record or discard previous records.
            if not line.endswith(b'\n'):
                continue
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    result.append(item)
            except (ValueError, UnicodeError):
                continue
    return result


class ReplayStore:
    def __init__(self, path=None, *, max_runs=20, max_bytes=512 * 1024 ** 2,
                 max_run_bytes=64 * 1024 ** 2, sample_hz=50, frame_hz=5,
                 max_samples=90_000, max_frames=1800, max_duration_s=1800):
        self.path = Path(path if path is not None else ROOT / 'build' / 'replays').resolve()
        self.path.mkdir(parents=True, exist_ok=True)
        for name, value, minimum in (
                ('max_runs', max_runs, 1), ('max_bytes', max_bytes, 4096),
                ('max_run_bytes', max_run_bytes, 4096), ('max_samples', max_samples, 1),
                ('max_frames', max_frames, 1)):
            if type(value) is not int or value < minimum:
                raise ValueError(name + '无效。')
        for name, value in (('sample_hz', sample_hz), ('frame_hz', frame_hz),
                            ('max_duration_s', max_duration_s)):
            if _number(value, name) <= 0:
                raise ValueError(name + '必须大于零。')
        self.max_runs, self.max_bytes = max_runs, max_bytes
        self.max_run_bytes = min(max_run_bytes, max_bytes)
        self.sample_interval, self.frame_interval = 1 / sample_hz, 1 / frame_hz
        self.max_samples, self.max_frames = max_samples, max_frames
        self.max_duration_s = float(max_duration_s)
        self.lock = threading.RLock()
        self._metadata, self._sizes, self._active = {}, {}, {}
        self._discover()
        self._prune()

    def _directory(self, ident):
        if not isinstance(ident, str) or RUN_ID.fullmatch(ident) is None:
            raise ValueError('回放 ID 无效。')
        path = self.path / ident
        if path.is_symlink() or path.resolve().parent != self.path:
            raise ValueError('回放路径无效。')
        return path

    def _discover(self):
        for directory in self.path.iterdir():
            if not directory.is_dir() or directory.is_symlink() or not RUN_ID.fullmatch(directory.name):
                continue
            try:
                metadata = json.loads((directory / 'run.json').read_text(encoding='utf-8'))
                if metadata.get('id') != directory.name or metadata.get('source') not in ('simulation', 'vehicle'):
                    continue
                self._metadata[directory.name] = metadata
                self._sizes[directory.name] = sum(p.stat().st_size for p in directory.rglob('*') if p.is_file())
                if metadata.get('status') == 'recording':
                    samples = _read_jsonl(directory / 'samples.jsonl')
                    frames = self._frames(directory)
                    metadata.update(status='interrupted', active=False, close_reason='process_restart',
                                    sample_count=len(samples), frame_count=len(frames))
                    metadata['duration_s'] = max([float(metadata.get('duration_s', 0)),
                                                 *[float(item.get('time_s', 0)) for item in samples + frames]])
                    self._write_manifest(directory.name)
            except (OSError, ValueError, TypeError, AttributeError):
                self._metadata.pop(directory.name, None)
                self._sizes.pop(directory.name, None)

    def _write_manifest(self, ident):
        directory = self._directory(ident)
        target, temporary = directory / 'run.json', directory / 'run.json.tmp'
        self._metadata[ident]['bytes'] = self._sizes.get(ident, 0)
        data = _json_bytes(self._metadata[ident])
        previous = target.stat().st_size if target.exists() else 0
        with temporary.open('wb') as stream:
            stream.write(data)
            stream.flush()
        os.replace(temporary, target)
        self._sizes[ident] = self._sizes.get(ident, 0) + len(data) - previous
        self._metadata[ident]['bytes'] = self._sizes[ident]

    def _prune(self, required=0, *, protected=None, extra_runs=0):
        candidates = sorted((ident for ident in self._metadata
                             if ident not in self._active and ident != protected),
                            key=lambda ident: (self._metadata[ident].get('started_at', ''), ident))
        while (len(self._metadata) + extra_runs > self.max_runs
               or sum(self._sizes.values()) + required > self.max_bytes):
            if not candidates:
                return False
            ident = candidates.pop(0)
            directory = self._directory(ident)
            # Both the UUID spelling and final resolved parent are checked
            # before this deletion; unrelated directories are never retained
            # as candidates or removed to make space.
            shutil.rmtree(directory)
            self._metadata.pop(ident, None)
            self._sizes.pop(ident, None)
        return True

    def _reserve(self, run, data_size):
        # Atomic manifest replacement temporarily needs a second manifest.
        allowance = len(_json_bytes(run._metadata)) + 512
        if self._sizes[run.id] + data_size + allowance > self.max_run_bytes:
            return False
        return self._prune(data_size + allowance, protected=run.id)

    def begin(self, source, title=None, metadata=None):
        if source not in ('simulation', 'vehicle'):
            raise ValueError('source 必须是 simulation 或 vehicle。')
        if title is not None and (not isinstance(title, str) or len(title) > 160):
            raise ValueError('回放标题最长 160 字符。')
        details = _json_dict(metadata, 'metadata')
        with self.lock:
            if not self._prune(2 * len(_json_bytes(details)) + 2048, extra_runs=1):
                raise RuntimeError('回放存储已满，请先停止正在记录的运行。')
            ident = uuid.uuid4().hex
            directory = self._directory(ident)
            directory.mkdir()
            info = dict(id=ident, source=source, title=title or ('仿真记录' if source == 'simulation' else '实车记录'),
                        started_at=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                        duration_s=0., sample_count=0, frame_count=0, status='recording', active=True, close_reason=None,
                        dropped_samples=0, dropped_frames=0, metadata=details, bytes=0)
            if 2 * len(_json_bytes(info)) + 1024 > self.max_run_bytes:
                directory.rmdir()
                raise ValueError('metadata 超过当前单次记录容量。')
            self._metadata[ident], self._sizes[ident] = info, 0
            try:
                self._write_manifest(ident)
                run = Run(self, ident)
                self._active[ident] = run
                return run
            except Exception:
                self._metadata.pop(ident, None)
                self._sizes.pop(ident, None)
                shutil.rmtree(self._directory(ident))
                raise

    def list(self):
        with self.lock:
            result = []
            for ident, metadata in self._metadata.items():
                item = copy.deepcopy(metadata)
                item['bytes'] = self._sizes[ident]
                result.append(item)
            return sorted(result, key=lambda item: (item['started_at'], item['id']), reverse=True)

    def _frames(self, directory):
        frames = []
        for item in _read_jsonl(directory / 'frames.jsonl'):
            index = item.get('index')
            if type(index) is int and index >= 0 and (directory / f'frame_{index:06d}.bin').is_file():
                frames.append(item)
        return frames

    def load(self, ident):
        with self.lock:
            directory = self._directory(ident)
            if ident not in self._metadata:
                raise KeyError('未找到该回放。')
            result = copy.deepcopy(self._metadata[ident])
            result['bytes'] = self._sizes[ident]
            result['samples'] = _read_jsonl(directory / 'samples.jsonl')
            result['frames'] = self._frames(directory)
            result['sample_count'], result['frame_count'] = len(result['samples']), len(result['frames'])
            return result

    def frame(self, ident, index):
        if type(index) is not int or index < 0:
            raise ValueError('图像索引无效。')
        with self.lock:
            directory = self._directory(ident)
            if ident not in self._metadata:
                raise KeyError('未找到该回放。')
            for item in self._frames(directory):
                if item['index'] == index:
                    return (directory / f'frame_{index:06d}.bin').read_bytes(), item['format']
            raise KeyError('未找到该回放图像。')

    def close(self):
        with self.lock:
            for run in list(self._active.values()):
                run.close('store_closed')


class Run:
    def __init__(self, store, ident):
        self.store, self.id = store, ident
        self._metadata = store._metadata[ident]
        self._directory = store._directory(ident)
        self._samples = (self._directory / 'samples.jsonl').open('ab', buffering=0)
        self._frames = (self._directory / 'frames.jsonl').open('ab', buffering=0)
        self._last_sample = None
        self._last_frames = {}
        self._last_checkpoint = time.monotonic()
        self.closed = False

    def _checkpoint(self, force=False):
        if force or time.monotonic() - self._last_checkpoint >= 1.:
            self.store._write_manifest(self.id)
            self._last_checkpoint = time.monotonic()

    def _time(self, value):
        timestamp = _timestamp(value)
        self._metadata['duration_s'] = max(self._metadata['duration_s'], min(timestamp, self.store.max_duration_s))
        if timestamp > self.store.max_duration_s:
            self.close('duration_limit')
            return None
        return timestamp

    def sample(self, time_s, pose=None, estimate=None, channels=None, *, force=False):
        if type(force) is not bool:
            raise ValueError('force 必须是布尔值。')
        record = dict(time_s=_timestamp(time_s), pose=_pose(pose), estimate=_pose(estimate),
                      channels=_json_dict(channels, 'channels'))
        with self.store.lock:
            if self.closed:
                return False
            timestamp = self._time(record['time_s'])
            if timestamp is None:
                return False
            if (self._last_sample is not None and (timestamp < self._last_sample
                    or (not force and timestamp - self._last_sample < self.store.sample_interval - 1e-9))):
                self._metadata['dropped_samples'] += 1
                self._checkpoint()
                return False
            line = _json_bytes(record) + b'\n'
            if (self._metadata['sample_count'] >= self.store.max_samples
                    or not self.store._reserve(self, len(line))):
                self._metadata['dropped_samples'] += 1
                self.close('storage_limit')
                return False
            self._samples.write(line)
            self.store._sizes[self.id] += len(line)
            self._metadata['sample_count'] += 1
            self._last_sample = timestamp
            self._checkpoint()
            return True

    def frame(self, time_s, width, height, format, data, kind='raw'):
        timestamp = _timestamp(time_s)
        if (type(width) is not int or type(height) is not int or width <= 0 or height <= 0
                or width * height > MAX_PIXELS):
            raise ValueError('图像尺寸无效或超过 1920×1080 像素。')
        if format not in ('gray8', 'rgb24', 'jpeg') or kind not in ('raw', 'processed'):
            raise ValueError('图像格式或类别无效。')
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ValueError('图像数据必须是 bytes。')
        data = bytes(data)
        if not data or len(data) > MAX_FRAME_BYTES:
            raise ValueError('图像数据为空或超过 4 MB。')
        if format in ('gray8', 'rgb24') and len(data) != width * height * (3 if format == 'rgb24' else 1):
            raise ValueError('图像字节数与尺寸不符。')
        if format == 'jpeg' and not (data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')):
            raise ValueError('JPEG 数据缺少起止标记。')
        with self.store.lock:
            if self.closed or self._time(timestamp) is None:
                return False
            previous = self._last_frames.get(kind)
            if previous is not None and timestamp - previous < self.store.frame_interval - 1e-9:
                self._metadata['dropped_frames'] += 1
                self._checkpoint()
                return False
            index = self._metadata['frame_count']
            record = dict(time_s=timestamp, width=width, height=height, format=format, kind=kind, index=index)
            line = _json_bytes(record) + b'\n'
            if index >= self.store.max_frames or not self.store._reserve(self, len(data) + len(line)):
                self._metadata['dropped_frames'] += 1
                # Frames reaching their separate cap should not discard the
                # rest of the much smaller telemetry/trajectory recording.
                self._checkpoint()
                return False
            path = self._directory / f'frame_{index:06d}.bin'
            with path.open('wb') as stream:
                stream.write(data)
                stream.flush()
            self._frames.write(line)
            self.store._sizes[self.id] += len(data) + len(line)
            self._metadata['frame_count'] += 1
            self._last_frames[kind] = timestamp
            self._checkpoint()
            return True

    def close(self, reason='stopped'):
        if not isinstance(reason, str) or len(reason) > 160:
            raise ValueError('关闭原因最长 160 字符。')
        with self.store.lock:
            if self.closed:
                return
            self.closed = True
            self._samples.close()
            self._frames.close()
            self._metadata.update(status='closed', active=False, close_reason=reason)
            self._checkpoint(force=True)
            self.store._active.pop(self.id, None)
            self.store._prune()


class EncoderGyroOdometry:
    """A relative estimate, never a claim of externally measured true pose.

    Positive wheel differential and gyro rate both turn left. Isolated duplicate
    or late packets are ignored. Gaps and substantial clock rollback re-anchor
    timing without extrapolating through missing data. Call reset on reconnect
    when a clock restart cannot be distinguished from delayed packets.
    """
    def __init__(self, track_width_m=.155, gyro_weight=.8, *, max_gap_s=.25):
        self.track_width_m = _number(track_width_m, 'track_width_m')
        self.gyro_weight = _number(gyro_weight, 'gyro_weight')
        self.max_gap_s = _number(max_gap_s, 'max_gap_s')
        if self.track_width_m <= 0 or not 0 <= self.gyro_weight <= 1 or self.max_gap_s <= 0:
            raise ValueError('里程计轮距、融合权重或最大间隔无效。')
        self.reset()

    def reset(self, pose=(0., 0., 0.)):
        value = _pose(pose)
        self._pose = [value['x_m'], value['y_m'], value['yaw_deg']]
        self._time_s = None
        self._speed = self._omega = 0.
        return list(self._pose)

    def update(self, time_s, left_m_s, right_m_s, yaw_deg_s):
        timestamp = _timestamp(time_s)
        left, right, gyro = (_number(value) for value in (left_m_s, right_m_s, yaw_deg_s))
        speed = (left + right) / 2
        omega = ((1 - self.gyro_weight) * (right - left) / self.track_width_m
                 + self.gyro_weight * math.radians(gyro))
        if self._time_s is None:
            self._time_s, self._speed, self._omega = timestamp, speed, omega
            return list(self._pose)
        dt = timestamp - self._time_s
        if dt <= 0:
            if dt < -self.max_gap_s:
                self._time_s, self._speed, self._omega = timestamp, speed, omega
            return list(self._pose)
        if dt <= self.max_gap_s:
            distance = .5 * (speed + self._speed) * dt
            angle = .5 * (omega + self._omega) * dt
            midpoint = math.radians(self._pose[2]) + angle / 2
            half = angle / 2
            scale = math.sin(half) / half if abs(half) > 1e-10 else 1 - half * half / 6
            self._pose[0] += distance * scale * math.cos(midpoint)
            self._pose[1] += distance * scale * math.sin(midpoint)
            self._pose[2] += math.degrees(angle)
        self._time_s, self._speed, self._omega = timestamp, speed, omega
        return list(self._pose)
