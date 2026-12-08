"""Hardware-only GV1 protocol, recording lifecycle and portable encoder checks."""
import base64
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from hardware_link import (MAX_IMAGE_BASE64, MAX_VISION_LINE, Telemetry,
                           parse_vision_frame)
from replay_store import ReplayStore


def gc(seq, stamp, left=0, right=0):
    return f'GC1,{seq},{stamp},{left},{right},0,12,0,0'.encode('ascii')


def gv(stamp, width=4, height=3, payload=None, image_format='gray8'):
    if payload is None:
        payload = bytes(range(width * height))
    return f'GV1,{stamp},{width},{height},{image_format},'.encode('ascii') + base64.b64encode(payload)


class FakeRun:
    def __init__(self, ident):
        self.id = ident
        self.samples = []
        self.frames = []
        self.reason = None

    def sample(self, stamp, pose=None, estimate=None, channels=None):
        self.samples.append(dict(time_s=stamp, pose=pose, estimate=estimate, channels=channels))
        return True

    def frame(self, stamp, width, height, image_format, data, kind='raw'):
        self.frames.append(dict(time_s=stamp, width=width, height=height,
                                format=image_format, data=data, kind=kind))
        return True

    def close(self, reason):
        self.reason = reason


class FakeStore:
    def __init__(self):
        self.runs = []
        self.requests = []

    def begin(self, **metadata):
        self.requests.append(metadata)
        run = FakeRun(str(len(self.runs) + 1))
        self.runs.append(run)
        return run


class VisionProtocolTests(unittest.TestCase):
    def test_gray_exact_dimensions_ascii_and_size_limits(self):
        frame = parse_vision_frame(gv(0xffffffff))
        self.assertEqual((frame['t_ms'], frame['data']), (0xffffffff, bytes(range(12))))
        maximum = bytes(320 * 240)
        self.assertEqual(len(parse_vision_frame(gv(3, 320, 240, maximum))['data']), len(maximum))
        invalid = [b'GV1,0,4,3,gray8,%%%%', gv(0, payload=b'short'),
                   gv(0, 321, 240, b'x'), gv(0, 1, 241, b'x'),
                   b'GV1,0,0,1,gray8,AA==', b'GV1,-1,1,1,gray8,AA==',
                   b'GV1,4294967296,1,1,gray8,AA==', b'GV1,0,1,1,rgb24,AA==',
                   b'GV1,0,1,1,gray8,\xff',
                   b'GV1,0,1,1,gray8,' + b'A' * (MAX_IMAGE_BASE64 + 4),
                   b'GV1,' + b'x' * MAX_VISION_LINE]
        for line in invalid:
            with self.subTest(line=line[:70]), self.assertRaises((ValueError, UnicodeError)):
                parse_vision_frame(line)

    def test_jpeg_dimensions_checked_without_decode_allocation(self):
        # Minimal header-shaped JPEG is sufficient for the bounded header
        # validator; replay and browser still own actual image decompression.
        jpeg = (b'\xff\xd8\xff\xc0\x00\x0b\x08\x00\x03\x00\x04'
                b'\x01\x01\x11\x00\xff\xd9')
        self.assertEqual(parse_vision_frame(gv(2, payload=jpeg, image_format='jpeg'))['data'], jpeg)
        with self.assertRaises(ValueError):
            parse_vision_frame(gv(2, 3, 4, jpeg, 'jpeg'))
        with self.assertRaises(ValueError):
            parse_vision_frame(gv(2, payload=b'notjpeg', image_format='jpeg'))

    def test_delayed_and_reordered_images_do_not_reset_gc_clock_or_camera(self):
        link = Telemetry(FakeStore())
        link.source = 'serial'
        link.accept(gc(10, 1000))
        link.accept(gc(11, 1100))
        link.accept(gv(1090))
        self.assertAlmostEqual(link.snapshot()['camera']['time_s'], .09)
        link.accept(gv(1040))
        self.assertEqual(link.snapshot()['camera']['t_ms'], 1090)
        link.accept(gc(12, 1200))
        state = link.snapshot()
        self.assertEqual((state['received'], state['lost'], state['latest']['elapsed_ms']), (3, 0, 200))
        self.assertEqual(state['bad'], 0)

    def test_pending_frame_and_unsigned_clock_wrap(self):
        link = Telemetry(FakeStore())
        link.accept(gv(0xfffffffa))
        self.assertIsNone(link.snapshot()['camera'])
        link.accept(gc(0xffffffff, 0xfffffffa))
        link.accept(gc(0, 14))
        link.accept(gv(4))
        state = link.snapshot()
        self.assertEqual(state['latest']['elapsed_ms'], 20)
        self.assertAlmostEqual(state['camera']['time_s'], .01)
        link.accept(gv(2000))
        self.assertEqual(link.snapshot()['frames_bad'], 1)
        self.assertEqual(link.snapshot()['latest']['elapsed_ms'], 20)


class AutomaticHardwareRecordingTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.link = Telemetry(self.store)
        self.link.source = 'serial'
        self.seq = 0

    def feed(self, stamp, speed=0):
        self.link.accept(gc(self.seq, stamp, speed, speed))
        self.seq += 1

    def test_debounce_pre_roll_camera_stop_and_next_run(self):
        for stamp in (0, 50, 100):
            self.feed(stamp)
        self.link.accept(gv(50))
        self.feed(150, .1)
        self.feed(200, 0)  # A movement spike must not start a run.
        self.assertEqual(len(self.store.runs), 0)
        for stamp in (250, 300, 350, 400):
            self.feed(stamp, .2)
        self.assertTrue(self.link.snapshot()['recording'])
        run = self.store.runs[0]
        self.assertEqual(run.samples[0]['time_s'], 0)
        self.assertEqual(run.frames[0]['data'], bytes(range(12)))
        self.assertTrue(any(s['estimate'][0] > 0 for s in run.samples))
        for stamp in range(450, 2451, 50):
            self.feed(stamp)
        self.assertFalse(self.link.snapshot()['recording'])
        self.assertEqual(run.reason, 'stationary')
        self.assertEqual(self.link.snapshot()['last_run_id'], run.id)
        for stamp in (2500, 2550, 2600, 2650):
            self.feed(stamp, .2)
        self.assertEqual(len(self.store.runs), 2)
        self.assertEqual(self.store.runs[1].samples[0]['estimate'], [0.0, 0.0, 0.0])
        self.link.close()
        self.assertEqual(self.store.runs[-1].reason, 'disconnected')

    def test_manual_override_survives_stopped_and_manual_stop_requires_rearm(self):
        self.feed(0)
        self.assertTrue(self.link.start_recording('test manual')['recording'])
        for stamp in range(100, 2501, 100):
            self.feed(stamp)
        self.assertTrue(self.link.snapshot()['recording'])
        self.link.stop_recording()
        for stamp in range(2600, 3601, 100):
            self.feed(stamp, .2)
        self.assertEqual(len(self.store.runs), 1)
        self.assertEqual(self.store.runs[0].reason, 'manual_stop')
        for stamp in range(3700, 5801, 100):
            self.feed(stamp)
        for stamp in (5900, 6000, 6100):
            self.feed(stamp, .2)
        self.assertEqual(len(self.store.runs), 2)

    def test_each_run_rotates_and_translates_from_first_pre_roll_pose(self):
        self.link._sample_pre_roll.extend([
            dict(time_s=8.0, estimate=[4.0, 5.0, 90.0], channels={}),
            dict(time_s=8.2, estimate=[4.0, 6.0, 100.0], channels={}),
        ])
        self.link.start_recording()
        samples = self.store.runs[0].samples
        self.assertEqual(samples[0]['estimate'], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(samples[1]['estimate'][0], 1.0)
        self.assertAlmostEqual(samples[1]['estimate'][1], 0.0)
        self.assertEqual(samples[1]['estimate'][2], 10.0)
        self.assertAlmostEqual(samples[1]['time_s'], .2)

    def test_shared_store_receives_binary_camera_and_demo_is_explicit(self):
        with tempfile.TemporaryDirectory() as temp:
            store = ReplayStore(temp)
            link = Telemetry(store)
            link.source = 'demo'
            for seq, stamp in enumerate((0, 50, 100, 150, 200)):
                link.accept(gc(seq, stamp, .2, .2))
            link.accept(gv(100))
            ident = link.snapshot()['recording_run_id']
            self.assertTrue(ident)
            link.close()
            files = list(Path(temp).rglob('*'))
            json_text = '\n'.join(p.read_text('utf-8') for p in files if p.suffix in ('.json', '.jsonl'))
            self.assertIn('demo', json_text)
            self.assertIn('estimate', json_text)
            self.assertIn('gray8', json_text)
            self.assertTrue(any(p.is_file() and p.read_bytes() == bytes(range(12)) for p in files))

    def test_storage_auto_close_updates_recording_state_without_restarting(self):
        with tempfile.TemporaryDirectory() as temp:
            link = Telemetry(ReplayStore(temp, max_samples=1))
            link.source = 'serial'
            link.accept(gc(0, 0))
            link.start_recording()
            link.accept(gc(1, 50, .2, .2))
            self.assertFalse(link.snapshot()['recording'])
            self.assertTrue(link.snapshot()['last_run_id'])
            for seq, stamp in enumerate((100, 150, 200, 250), start=2):
                link.accept(gc(seq, stamp, .2, .2))
            self.assertFalse(link.snapshot()['recording'])

    def test_real_reader_stub_discards_oversize_then_recovers_and_reads_image(self):
        try:
            import serial
        except ImportError:
            self.skipTest('pyserial required for read-only serial stub')
        class Port:
            def __init__(self):
                self.data = bytearray(b'GV1,' + b'X' * MAX_VISION_LINE + b'\n' + gc(0, 0) + b'\n' + gv(0) + b'\n')
                self.closed = False
            def open(self):
                pass
            def close(self):
                self.closed = True
            @property
            def in_waiting(self):
                return len(self.data)
            def read(self, count):
                block = bytes(self.data[:count])
                del self.data[:count]
                if not block:
                    time.sleep(.005)
                return block
        port = Port()
        with patch('hardware_link.serial_ports', return_value={'available': True, 'ports': [{'port': 'TEST'}]}), patch('serial.Serial', return_value=port):
            self.link.connect('TEST')
            deadline = time.monotonic() + 2
            while self.link.snapshot()['frames_received'] < 1 and time.monotonic() < deadline:
                time.sleep(.01)
            state = self.link.snapshot()
            self.link.close()
        self.assertEqual((state['received'], state['frames_received'], state['bad']), (1, 1, 1))
        self.assertEqual(state['camera']['width'], 4)
        self.assertTrue(port.closed)


class Encoder(ctypes.Structure):
    _fields_ = [('data', ctypes.POINTER(ctypes.c_uint8)), ('length', ctypes.c_size_t),
                ('offset', ctypes.c_size_t), ('header_length', ctypes.c_size_t),
                ('header_offset', ctypes.c_size_t), ('header', ctypes.c_char * 64), ('done', ctypes.c_uint8)]


class FirmwareVisionEncoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which('gcc') or shutil.which('clang')
        if not compiler:
            raise unittest.SkipTest('GCC/Clang required for camera encoder host test')
        cls.temp = tempfile.TemporaryDirectory(prefix='gatecar-vision-encoder-')
        cls.addClassCleanup(cls.temp.cleanup)
        output = Path(cls.temp.name) / ('encoder.dll' if os.name == 'nt' else 'encoder.so')
        source = Path(__file__).resolve().parent / 'sdk/gatecar_vision_telemetry.c'
        cmd = [compiler, '-std=c99', '-Wall', '-Wextra', '-Werror', '-pedantic', '-O2', '-shared']
        if os.name != 'nt':
            cmd.append('-fPIC')
        result = subprocess.run(cmd + [str(source), '-o', str(output)], capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.lib = ctypes.CDLL(str(output))
        cls.lib.gatecar_vision_begin.argtypes = [ctypes.POINTER(Encoder), ctypes.c_uint32, ctypes.c_uint16,
                                               ctypes.c_uint16, ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
        cls.lib.gatecar_vision_begin.restype = ctypes.c_int
        cls.lib.gatecar_vision_next.argtypes = [ctypes.POINTER(Encoder), ctypes.POINTER(ctypes.c_char), ctypes.c_size_t]
        cls.lib.gatecar_vision_next.restype = ctypes.c_size_t
        if os.name == 'nt':
            import _ctypes
            cls.addClassCleanup(lambda: _ctypes.FreeLibrary(cls.lib._handle))

    def test_chunks_round_trip_gray_all_padding_sizes_and_full_frame(self):
        for size in (1, 2, 3, 4, 188 * 120, 320 * 240):
            width, height = (size, 1) if size < 5 else (188, 120) if size == 188 * 120 else (320, 240)
            payload = bytes(i % 256 for i in range(size))
            data = (ctypes.c_uint8 * size).from_buffer_copy(payload)
            for capacity in (4, 7, 128):
                encoder = Encoder()
                self.assertEqual(self.lib.gatecar_vision_begin(ctypes.byref(encoder), 0xffffffff, width, height, 0, data, size), 1)
                blocks = []
                for _ in range((size * 2 + 200) // 4 + 100):
                    memory = ctypes.create_string_buffer(capacity + 1)
                    memory[capacity] = b'!'
                    count = self.lib.gatecar_vision_next(ctypes.byref(encoder), memory, capacity)
                    self.assertEqual(memory[capacity], b'!')
                    self.assertLessEqual(count, capacity)
                    if count:
                        blocks.append(memory.raw[:count])
                    if encoder.done:
                        break
                self.assertTrue(encoder.done)
                line = b''.join(blocks)
                self.assertTrue(line.endswith(b'\n'))
                decoded = parse_vision_frame(line)
                self.assertEqual(decoded['data'], payload)
                self.assertEqual(decoded['t_ms'], 0xffffffff)

    def test_invalid_arguments_and_tiny_chunk_do_not_consume_state(self):
        encoder = Encoder()
        data = (ctypes.c_uint8 * 3)(1, 2, 3)
        self.assertEqual(self.lib.gatecar_vision_begin(ctypes.byref(encoder), 0, 4, 1, 0, data, 3), 0)
        self.assertTrue(encoder.done)
        self.assertEqual(self.lib.gatecar_vision_begin(ctypes.byref(encoder), 0, 3, 1, 0, data, 3), 1)
        buffer = ctypes.create_string_buffer(3)
        self.assertEqual(self.lib.gatecar_vision_next(ctypes.byref(encoder), buffer, 3), 0)
        self.assertEqual((encoder.offset, encoder.header_offset), (0, 0))


if __name__ == '__main__':
    unittest.main()
