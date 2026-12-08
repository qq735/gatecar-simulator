"""Receive GC1 sensor telemetry and GV1 camera frames; never write to a vehicle."""
import base64
import binascii
from collections import deque
import csv
import io
import math
import threading
import time

from replay_store import EncoderGyroOdometry, ReplayStore

FIELDS = ('seq', 't_ms', 'left_m_s', 'right_m_s', 'yaw_deg_s', 'battery_v', 'left_pwm', 'right_pwm')
BAUD_RATES = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)
U32 = 0xffffffff
MAX_TELEMETRY_LINE = 256
MAX_IMAGE_WIDTH = 320
MAX_IMAGE_HEIGHT = 240
MAX_IMAGE_BYTES = MAX_IMAGE_WIDTH * MAX_IMAGE_HEIGHT
MAX_IMAGE_BASE64 = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
MAX_VISION_LINE = MAX_IMAGE_BASE64 + 64
MAX_IMAGE_DELAY_MS = 15000
MAX_IMAGE_LEAD_MS = 1000
PRE_ROLL_S = 1.0
START_SPEED_M_S = .05
STOP_SPEED_M_S = .025
START_DEBOUNCE_S = .15
STOP_DEBOUNCE_S = 2.0


def parse_frame(line):
    """The existing GC1 schema and units remain unchanged."""
    if len(line) > MAX_TELEMETRY_LINE:
        raise ValueError('GC1 帧过长')
    items = line.decode('ascii').strip().split(',')
    if len(items) != 9 or items[0] != 'GC1':
        raise ValueError('无效 GC1 帧')
    values = [int(v) if index in (0, 1, 6, 7) else float(v) for index, v in enumerate(items[1:])]
    if not (all(math.isfinite(v) for v in values) and all(0 <= v <= U32 for v in values[:2])
            and all(abs(v) <= 10000 for v in values[6:]) and 0 <= values[5] <= 100):
        raise ValueError('GC1 数值超出范围')
    return dict(zip(FIELDS, values))


def _jpeg_dimensions(data):
    """Inspect bounded JPEG headers without allocating a decoded bitmap."""
    if len(data) < 12 or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise ValueError('JPEG 首尾标记不完整')
    offset = 2
    while offset < len(data) - 2:
        if data[offset] != 0xff:
            raise ValueError('JPEG 段标记无效')
        while offset < len(data) and data[offset] == 0xff:
            offset += 1
        if offset >= len(data):
            break
        marker = data[offset]
        offset += 1
        if marker in (0xda, 0xd9):
            break
        if marker == 0 or marker == 0xd8:
            raise ValueError('JPEG 段标记无效')
        if marker == 0x01 or 0xd0 <= marker <= 0xd7:
            continue
        if offset + 2 > len(data):
            break
        size = int.from_bytes(data[offset:offset + 2], 'big')
        if size < 2 or offset + size > len(data):
            raise ValueError('JPEG 段长度无效')
        if 0xc0 <= marker <= 0xcf and marker not in (0xc4, 0xc8, 0xcc):
            if size < 8 or data[offset + 2] != 8:
                raise ValueError('仅支持 8 位 JPEG')
            return (int.from_bytes(data[offset + 5:offset + 7], 'big'),
                    int.from_bytes(data[offset + 3:offset + 5], 'big'))
        offset += size
    raise ValueError('JPEG 缺少图像尺寸段')


def parse_vision_frame(line):
    """GV1,t_ms,width,height,gray8|jpeg,base64 + LF; all headers are ASCII."""
    if len(line) > MAX_VISION_LINE:
        raise ValueError('GV1 帧过长')
    items = line.decode('ascii').rstrip('\r\n').split(',')
    if len(items) != 6 or items[0] != 'GV1' or not all(v.isdigit() for v in items[1:4]):
        raise ValueError('无效 GV1 图像帧')
    stamp, width, height = map(int, items[1:4])
    image_format, encoded = items[4:]
    if not (0 <= stamp <= U32 and 1 <= width <= MAX_IMAGE_WIDTH and 1 <= height <= MAX_IMAGE_HEIGHT):
        raise ValueError('GV1 时间或尺寸超出范围')
    if image_format not in ('gray8', 'jpeg') or not encoded or len(encoded) > MAX_IMAGE_BASE64:
        raise ValueError('GV1 格式或编码长度无效')
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError('GV1 Base64 无效') from exc
    if not payload or len(payload) > MAX_IMAGE_BYTES:
        raise ValueError('GV1 图像数据过长')
    if image_format == 'gray8' and len(payload) != width * height:
        raise ValueError('GV1 灰度像素数量与尺寸不符')
    if image_format == 'jpeg' and _jpeg_dimensions(payload) != (width, height):
        raise ValueError('GV1 JPEG 实际尺寸与声明不符')
    return dict(t_ms=stamp, width=width, height=height, format=image_format, data=payload)


def serial_ports():
    try:
        from serial.tools import list_ports
    except ImportError:
        return dict(available=False, ports=[], error='请安装 pyserial：python -m pip install pyserial==3.5')
    return dict(available=True, ports=[dict(port=p.device, name=p.description)
                                     for p in sorted(list_ports.comports())])


class Telemetry:
    def __init__(self, store=None):
        self.lock = threading.Lock()
        self.lifecycle = threading.Lock()
        self.thread = None
        self.stop = None
        self.source = None
        self.port = None
        self.store = store
        self.odometry = EncoderGyroOdometry(track_width_m=.155, gyro_weight=.8)
        self.history = deque(maxlen=30000)
        self._run = None
        self._last_run_id = None
        self._reset_session_locked()

    def _reset_session_locked(self):
        self.error = ''
        self.recording_error = ''
        self.history.clear()
        self.last = None
        self.bad = self.lost = self.received = self.elapsed = 0
        self.last_receive = None
        self.frames_received = self.frames_bad = 0
        self.camera = None
        self._camera_receive = None
        self._camera_time = None
        self._pending_images = deque(maxlen=6)
        self._image_pre_roll = deque(maxlen=12)
        self._sample_pre_roll = deque(maxlen=200)
        self._moving_since = self._stopped_since = self._rearm_since = None
        self._auto_armed = True
        self._recording_mode = None
        self._run_origin = 0.0
        self._run_pose_origin = None
        self._last_record_sample = None
        self._last_run_id = None
        self.odometry.reset()

    def connect(self, port=None, baud=115200, *, demo=False):
        if type(baud) is not int or baud not in BAUD_RATES:
            raise ValueError('请选择支持的串口波特率。')
        with self.lifecycle:
            self._disconnect()
            serial_port = None
            if not demo:
                options = serial_ports()
                if not options['available']:
                    raise ValueError(options['error'])
                if port not in {item['port'] for item in options['ports']}:
                    raise ValueError('请选择当前已连接的串口。')
                import serial
                serial_port = serial.Serial(port=None, baudrate=baud, timeout=.15, rtscts=False, dsrdtr=False)
                serial_port.dtr = False
                serial_port.rts = False
                serial_port.port = port
                try:
                    serial_port.open()
                except (OSError, ValueError) as exc:
                    serial_port.close()
                    raise ValueError(f'打开 {port} 失败：{exc}') from exc
            with self.lock:
                self._reset_session_locked()
                self.source = 'demo' if demo else 'serial'
                self.port = port
                self.stop = threading.Event()
                runner = self._demo if demo else self._read_serial
                self.thread = threading.Thread(target=runner, args=() if demo else (serial_port,), daemon=True)
                self.thread.start()
        return self.snapshot()

    def _disconnect(self):
        if self.stop is not None:
            self.stop.set()
        if self.thread is not None:
            self.thread.join(1)
            if self.thread.is_alive():
                raise RuntimeError('串口仍在关闭，请稍后重试。')
        self.thread = None
        self.stop = None
        with self.lock:
            self._close_run_locked('disconnected')
            self.source = None
            self.port = None

    def close(self):
        with self.lifecycle:
            self._disconnect()

    def _close_run_locked(self, reason):
        run = self._run
        self._run = None
        self._recording_mode = None
        self._stopped_since = None
        if run is not None:
            self._last_run_id = run.id
            try:
                run.close(reason)
            except Exception as exc:
                self.recording_error = f'保存记录失败：{exc}'

    def _sample_run_locked(self, sample):
        if self._run is None or sample['time_s'] < self._run_origin:
            return
        stamp = sample['time_s'] - self._run_origin
        if self._last_record_sample is not None and stamp <= self._last_record_sample:
            return
        try:
            x, y, yaw = sample['estimate']
            if self._run_pose_origin is None:
                self._run_pose_origin = [x, y, yaw]
            ox, oy, heading = self._run_pose_origin
            angle = math.radians(heading)
            dx, dy = x-ox, y-oy
            estimate = [dx*math.cos(angle)+dy*math.sin(angle),
                        -dx*math.sin(angle)+dy*math.cos(angle), yaw-heading]
            self._run.sample(stamp, estimate=estimate, channels=sample['channels'])
            self._last_record_sample = stamp
            if getattr(self._run, 'closed', False):
                self._close_run_locked('recording_limit')
                self._auto_armed = False
        except Exception as exc:
            self.recording_error = f'记录遥测失败：{exc}'
            self._close_run_locked('recording_error')
            self._auto_armed = False

    def _frame_run_locked(self, frame):
        if self._run is None or frame['time_s'] < self._run_origin:
            return
        try:
            self._run.frame(frame['time_s'] - self._run_origin, frame['width'], frame['height'],
                            frame['format'], frame['data'], kind='raw')
            if getattr(self._run, 'closed', False):
                self._close_run_locked('recording_limit')
                self._auto_armed = False
        except Exception as exc:
            self.recording_error = f'记录图像失败：{exc}'
            self._close_run_locked('recording_error')
            self._auto_armed = False

    def _begin_run_locked(self, mode, title=None):
        if self._run is not None:
            if mode == 'manual':
                self._recording_mode = mode
            return
        if self.store is None:
            self.store = ReplayStore()
        label = title or ('演示遥测与相机（非实车）' if self.source == 'demo' else '实车遥测与相机')
        self._run_origin = self._sample_pre_roll[0]['time_s'] if self._sample_pre_roll else self.elapsed / 1000
        self._run_pose_origin = list(self._sample_pre_roll[0]['estimate']) if self._sample_pre_roll else None
        self._run = self.store.begin(source='vehicle', title=label, metadata={
            'connection_source': self.source or 'serial', 'demo': self.source == 'demo',
            'recording_mode': mode, 'protocols': ['GC1', 'GV1'],
            'track_width_m': .155, 'gyro_weight': .8, 'pre_roll_s': PRE_ROLL_S,
            'pose_is_estimate': True, 'start_threshold_m_s': START_SPEED_M_S,
            'stop_threshold_m_s': STOP_SPEED_M_S, 'stop_debounce_s': STOP_DEBOUNCE_S,
            'estimate_coordinate_frame': 'run_start', 'connection_time_origin_s': self._run_origin,
            'connection_pose_origin': self._run_pose_origin,
        })
        self._recording_mode = mode
        self._last_record_sample = None
        self.recording_error = ''
        for sample in self._sample_pre_roll:
            self._sample_run_locked(sample)
        for frame in sorted(self._image_pre_roll, key=lambda item: item['time_s']):
            self._frame_run_locked(frame)

    def start_recording(self, title=None):
        if title is not None and (not isinstance(title, str) or len(title) > 120):
            raise ValueError('记录标题必须为 120 字以内文本。')
        with self.lock:
            if self.source is None:
                raise ValueError('请先连接遥测或启动演示。')
            self._begin_run_locked('manual', title)
        return self.snapshot()

    def stop_recording(self):
        with self.lock:
            self._close_run_locked('manual_stop')
            # Respect a manual stop until the vehicle is stationary, instead
            # of immediately starting another automatic run while it moves.
            self._auto_armed = False
            self._moving_since = self._rearm_since = None
        return self.snapshot()

    def _automatic_recording_locked(self, sample):
        now = sample['time_s']
        channels = sample['channels']
        speed = max(abs(channels['left_m_s']), abs(channels['right_m_s']))
        if self._run is None and not self._auto_armed:
            if speed <= STOP_SPEED_M_S:
                if self._rearm_since is None:
                    self._rearm_since = now
                if now - self._rearm_since >= STOP_DEBOUNCE_S - 1e-9:
                    self._auto_armed = True
                    self._moving_since = None
            else:
                self._rearm_since = None
        if self._run is None and self._auto_armed and self.source is not None:
            if speed >= START_SPEED_M_S:
                if self._moving_since is None:
                    self._moving_since = now
                if now - self._moving_since >= START_DEBOUNCE_S - 1e-9:
                    try:
                        self._begin_run_locked('auto')
                    except Exception as exc:
                        self.recording_error = f'创建记录失败：{exc}'
                        self._auto_armed = False
            else:
                self._moving_since = None
        self._sample_run_locked(sample)
        if self._run is not None and self._recording_mode == 'auto':
            if speed <= STOP_SPEED_M_S:
                if self._stopped_since is None:
                    self._stopped_since = now
                if now - self._stopped_since >= STOP_DEBOUNCE_S - 1e-9:
                    self._close_run_locked('stationary')
                    self._moving_since = None
            else:
                self._stopped_since = None

    def _accept_image_locked(self, frame, received_at):
        if self.last is None:
            self._pending_images.append((frame, received_at))
            return
        # Only GC1 advances the clock. A camera frame can arrive several
        # seconds after capture without being mistaken for a device restart.
        delta = ((frame['t_ms'] - self.last['t_ms'] + 0x80000000) & U32) - 0x80000000
        if delta < -MAX_IMAGE_DELAY_MS or delta > MAX_IMAGE_LEAD_MS:
            self.frames_bad += 1
            self.bad += 1
            return
        stamp = max(0.0, (self.elapsed + delta) / 1000)
        timed = dict(frame, time_s=stamp)
        if stamp >= self.elapsed / 1000 - PRE_ROLL_S:
            self._image_pre_roll.append(timed)
        while self._image_pre_roll and self._image_pre_roll[0]['time_s'] < self.elapsed / 1000 - PRE_ROLL_S:
            self._image_pre_roll.popleft()
        self._frame_run_locked(timed)
        if self._camera_time is None or stamp >= self._camera_time:
            self._camera_time = stamp
            self._camera_receive = received_at
            self.camera = dict(t_ms=frame['t_ms'], time_s=stamp, width=frame['width'], height=frame['height'],
                               format=frame['format'], base64=base64.b64encode(frame['data']).decode('ascii'),
                               frame_id=self.frames_received)

    def accept(self, line):
        image_line = line.startswith(b'GV1,')
        try:
            frame = parse_vision_frame(line) if image_line else parse_frame(line)
        except (ValueError, UnicodeError, OverflowError):
            with self.lock:
                self.bad += 1
                if image_line:
                    self.frames_bad += 1
            return
        received_at = time.monotonic()
        with self.lock:
            if image_line:
                self.frames_received += 1
                self._accept_image_locked(frame, received_at)
                return
            if self.last is not None:
                delta = (frame['seq'] - self.last['seq']) & U32
                elapsed = (frame['t_ms'] - self.last['t_ms']) & U32
                if not delta or not elapsed or delta > U32 // 2 or elapsed > U32 // 2:
                    self.bad += 1
                    return
                self.lost += delta - 1
                self.elapsed += elapsed
            self.last = frame
            self.last_receive = received_at
            self.received += 1
            self.history.append(dict(elapsed_ms=self.elapsed, **frame))
            now = self.elapsed / 1000
            estimate = self.odometry.update(now, frame['left_m_s'], frame['right_m_s'], frame['yaw_deg_s'])
            sample = dict(time_s=now, estimate=list(estimate), channels=dict(frame))
            self._sample_pre_roll.append(sample)
            while self._sample_pre_roll and self._sample_pre_roll[0]['time_s'] < now - PRE_ROLL_S:
                self._sample_pre_roll.popleft()
            while self._pending_images:
                image, arrival = self._pending_images.popleft()
                self._accept_image_locked(image, arrival)
            self._automatic_recording_locked(sample)

    def _read_serial(self, port):
        line = bytearray()
        oversized = False
        try:
            while not self.stop.is_set():
                for byte in port.read(min(4096, max(1, port.in_waiting))):
                    if byte == 10:
                        self.accept(b'' if oversized else bytes(line))
                        line.clear()
                        oversized = False
                    elif not oversized:
                        line.append(byte)
                        limit = MAX_VISION_LINE if line.startswith(b'GV1,') else MAX_TELEMETRY_LINE
                        if len(line) > limit:
                            line.clear()
                            oversized = True
        except (OSError, ValueError) as exc:
            with self.lock:
                self.error = f'串口断开或读取失败：{exc}'
        finally:
            port.close()
            with self.lock:
                self._close_run_locked('disconnected')

    def _demo(self):
        index = 0
        try:
            while not self.stop.is_set():
                t = index * .05
                moving = 1 <= t % 10 < 6
                left = .55 + .15 * math.sin(t * 2) if moving else 0.0
                right = .60 + .12 * math.sin(t * 2 + .8) if moving else 0.0
                self.accept(f'GC1,{index & U32},{(index * 50) & U32},{left:.3f},{right:.3f},'
                            f'{math.degrees((right-left)/.155):.2f},11.80,'
                            f'{2800 if moving else 0},{3100 if moving else 0}'.encode('ascii'))
                if index % 4 == 0:
                    width, height = 188, 120
                    image = bytearray(width * height)
                    shift = int(12 * math.sin(t))
                    for y in range(height):
                        half = 9 + y // 3
                        middle = width // 2 + shift
                        start, end = max(0, middle-half), min(width, middle+half)
                        image[y * width + start:y * width + end] = bytes([235]) * (end-start)
                    header = f'GV1,{(index * 50) & U32},{width},{height},gray8,'.encode('ascii')
                    self.accept(header + base64.b64encode(image))
                if self.stop.wait(.05):
                    break
                index += 1
        finally:
            with self.lock:
                self._close_run_locked('disconnected')

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            age = None if self.last_receive is None else now - self.last_receive
            state = ('error' if self.source and self.error else 'disconnected' if not self.source
                     else 'live' if age is not None and age < 1.5 else 'waiting')
            camera = None if self.camera is None else dict(self.camera, age_s=now-self._camera_receive)
            return dict(status=state, source=self.source, port=self.port, error=self.error if self.source else '',
                        received=self.received, lost=self.lost, bad=self.bad,
                        latest=self.history[-1] if self.history else None,
                        samples=list(self.history)[-240:], retained=len(self.history), camera=camera,
                        frames_received=self.frames_received, frames_bad=self.frames_bad,
                        recording=self._run is not None, recording_run_id=self._run.id if self._run else None,
                        recording_mode=self._recording_mode, recording_error=self.recording_error,
                        last_run_id=self._last_run_id,
                        estimate=self._sample_pre_roll[-1]['estimate'] if self._sample_pre_roll else None)

    def csv(self):
        with self.lock:
            rows = list(self.history)
        result = io.StringIO()
        writer = csv.DictWriter(result, fieldnames=('elapsed_ms', *FIELDS))
        writer.writeheader()
        writer.writerows(rows)
        return result.getvalue()
