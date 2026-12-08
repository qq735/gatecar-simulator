import time
import unittest
from unittest.mock import patch

try:
    import serial
except ImportError:
    serial = None

from hardware_link import Telemetry, parse_frame


class HardwareLinkTests(unittest.TestCase):
    def test_receive_valid_invalid_and_missing_frames(self):
        link = Telemetry()
        link.accept(b'GC1,4294967295,4294967290,0.31,0.42,35.5,11.9,-1800,1900\r')
        link.accept(b'GC1,1,14,0.32,0.43,36.5,11.8,-1800,1900')
        link.accept(b'GC1,1,14,0.32,0.43,36.5,11.8,-1800,1900')
        link.accept(b'GC1,2,64,nan,0,0,12,0,0')
        state=link.snapshot()
        self.assertEqual((state['received'],state['lost'],state['bad']),(2,1,2))
        self.assertEqual(state['latest']['elapsed_ms'],20)
        self.assertIn('elapsed_ms,seq,t_ms',link.csv())
        with self.assertRaises(ValueError):
            parse_frame(b'GC1,2,64,0,0,0,12,10001,0')

    @unittest.skipUnless(serial, 'pyserial required for serial stub')
    def test_serial_reader_connects_and_closes_without_writing(self):
        class FakeSerial:
            def __init__(self, **kwargs):
                self.contents=bytearray(b'X'*270 + b'\nGC1,0,0,0.1,0.2,5,12,1200,2000\n')
                self.closed=False
            def open(self):
                pass
            def close(self):
                self.closed=True
            @property
            def in_waiting(self):
                return len(self.contents)
            def read(self,count):
                if not self.contents:
                    time.sleep(.01)
                    return b''
                data=bytes(self.contents[:min(20,count)])
                del self.contents[:len(data)]
                return data
        port=FakeSerial()
        link=Telemetry()
        with patch('hardware_link.serial_ports',return_value={'available':True,'ports':[{'port':'TEST'}]}), patch('serial.Serial',return_value=port):
            link.connect('TEST')
            try:
                until=time.monotonic()+1
                while not link.snapshot()['received'] and time.monotonic()<until:
                    time.sleep(.01)
                self.assertEqual(link.snapshot()['status'],'live')
                self.assertEqual(link.snapshot()['bad'],1)
                self.assertEqual(link.snapshot()['latest']['right_pwm'],2000)
            finally:
                link.close()
            self.assertTrue(port.closed)
            self.assertEqual(link.snapshot()['status'],'disconnected')
