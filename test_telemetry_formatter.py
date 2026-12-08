"""Host-compile the portable board GC1 formatter and check the wire contract."""
from pathlib import Path
import ctypes
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


class Sample(ctypes.Structure):
    _fields_ = [("seq", ctypes.c_uint32), ("t_ms", ctypes.c_uint32),
                ("left_mm_s", ctypes.c_int32), ("right_mm_s", ctypes.c_int32),
                ("yaw_mdeg_s", ctypes.c_int32), ("battery_mv", ctypes.c_uint32),
                ("left_pwm", ctypes.c_int32), ("right_pwm", ctypes.c_int32)]


class Order(ctypes.Structure):
    _fields_ = [("seq", ctypes.c_uint32), ("t_ms", ctypes.c_uint32),
                ("initialized", ctypes.c_uint8)]


class TelemetryFormatterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which("gcc") or shutil.which("clang")
        if not compiler:
            raise unittest.SkipTest("GCC or Clang is required for the portable C formatter host test")
        cls.temp = tempfile.TemporaryDirectory(prefix="gatecar-telemetry-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        library = Path(cls.temp.name) / ("telemetry.dll" if os.name == "nt" else "telemetry.so")
        command = [compiler, "-std=c99", "-Wall", "-Wextra", "-Werror", "-pedantic", "-O2", "-shared"]
        if os.name != "nt":
            command.append("-fPIC")
        command.extend([str(ROOT / "sdk/gatecar_telemetry.c"), "-o", str(library)])
        compiled = subprocess.run(command, capture_output=True, text=True, timeout=30)
        if compiled.returncode:
            raise AssertionError(compiled.stdout + compiled.stderr)
        cls.lib = ctypes.CDLL(str(library))
        cls.lib.gatecar_telemetry_format.argtypes = [ctypes.POINTER(ctypes.c_char), ctypes.c_size_t, ctypes.POINTER(Sample)]
        cls.lib.gatecar_telemetry_format.restype = ctypes.c_size_t
        cls.lib.gatecar_telemetry_format_ordered.argtypes = [ctypes.POINTER(ctypes.c_char), ctypes.c_size_t,
                                                           ctypes.POINTER(Order), ctypes.POINTER(Sample)]
        cls.lib.gatecar_telemetry_format_ordered.restype = ctypes.c_size_t
        if os.name == "nt":
            # Release the test-only DLL before TemporaryDirectory cleanup.
            import _ctypes
            cls.addClassCleanup(lambda: _ctypes.FreeLibrary(cls.lib._handle))

    def encode(self, sample, order=None, capacity=128):
        buffer = ctypes.create_string_buffer(max(capacity, 1))
        if order is None:
            size = self.lib.gatecar_telemetry_format(buffer, capacity, ctypes.byref(sample))
        else:
            size = self.lib.gatecar_telemetry_format_ordered(buffer, capacity, ctypes.byref(order), ctypes.byref(sample))
        return size, buffer.value

    def test_exact_units_signs_and_lf_frame(self):
        sample = Sample(42, 12345, -1250, 1, -90001, 12345, -10000, 10000)
        expected = b"GC1,42,12345,-1.250,0.001,-90.001,12.345,-10000,10000\n"
        size, line = self.encode(sample)
        self.assertEqual(line, expected)
        self.assertEqual(size, len(expected))
        self.assertEqual(len(line.rstrip(b"\n").split(b",")), 9)
        self.assertNotIn(b"\r", line)

    def test_full_integer_boundaries_fit_declared_capacity(self):
        sample = Sample(0xffffffff, 0xffffffff, -2147483648, 2147483647, -2147483648,
                        0xffffffff, -10000, 10000)
        expected = (b"GC1,4294967295,4294967295,-2147483.648,2147483.647,"
                    b"-2147483.648,4294967.295,-10000,10000\n")
        self.assertEqual(self.encode(sample), (len(expected), expected))
        self.assertLessEqual(len(expected) + 1, 128)

    def test_truncation_never_exposes_partial_frame_or_writes_past_buffer(self):
        sample = Sample(0, 0, 0, 0, 0, 0, 0, 0)
        length, expected = self.encode(sample)
        self.assertEqual(self.encode(sample, capacity=length + 1), (length, expected))
        for capacity in (0, 1, 4, length):
            memory = (ctypes.c_ubyte * 160)(*([0xa5] * 160))
            pointer = ctypes.cast(memory, ctypes.POINTER(ctypes.c_char))
            size = self.lib.gatecar_telemetry_format(pointer, capacity, ctypes.byref(sample))
            self.assertEqual(size, 0)
            if capacity:
                self.assertEqual(memory[0], 0)
            self.assertTrue(all(value == 0xa5 for value in memory[capacity:]))
        self.assertEqual(self.lib.gatecar_telemetry_format(None, 0, None), 0)

    def test_invalid_pwm_rejected_and_order_not_committed_on_failure(self):
        for value in (-10001, 10001, -2147483648, 2147483647):
            for field in ("left_pwm", "right_pwm"):
                sample = Sample(1, 10, 0, 0, 0, 0, 0, 0)
                setattr(sample, field, value)
                self.assertEqual(self.encode(sample), (0, b""))
        state = Order()
        sample = Sample(1, 10, 0, 0, 0, 0, 0, 0)
        self.assertEqual(self.encode(sample, state, capacity=2), (0, b""))
        self.assertEqual(state.initialized, 0)
        self.assertGreater(self.encode(sample, state)[0], 0)
        self.assertEqual((state.seq, state.t_ms, state.initialized), (1, 10, 1))

    def test_forward_sequence_time_wrap_and_stale_rejection(self):
        state = Order()
        before = Sample(0xffffffff, 0xfffffffa, 0, 0, 0, 12000, 0, 0)
        self.assertGreater(self.encode(before, state)[0], 0)
        wrapped = Sample(0, 4, 0, 0, 0, 12000, 0, 0)
        self.assertGreater(self.encode(wrapped, state)[0], 0)
        for seq, stamp in [(0, 5), (1, 4), (0xffffffff, 5), (1, 3), (0x80000000, 5), (1, 0x80000004)]:
            stale = Sample(seq, stamp, 0, 0, 0, 12000, 0, 0)
            self.assertEqual(self.encode(stale, state), (0, b""))
            self.assertEqual((state.seq, state.t_ms), (0, 4))
        forward = Sample(1, 5, 0, 0, 0, 12000, 0, 0)
        self.assertGreater(self.encode(forward, state)[0], 0)


if __name__ == "__main__":
    unittest.main()
