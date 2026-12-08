"""Record actual simulation steps and serve synced camera and trajectory data."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server import Server
from track import Track


class ReplayRuntimeTests(unittest.TestCase):
    def run_request(self, path, payload=None):
        body = None if payload is None else json.dumps(payload).encode('utf-8')
        return urlopen(Request(self.url + path, data=body,
                               headers={'Content-Type': 'application/json'}), timeout=10)

    def json(self, path, payload=None):
        with self.run_request(path, payload) as response:
            return json.load(response)

    def test_simulation_replay_saved_and_local_only(self):
        track = Track(Path(__file__).with_name('data') / 'course.json')
        with tempfile.TemporaryDirectory() as temp:
            server = Server(('127.0.0.1', 0), track, replay_dir=temp)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.url = f'http://127.0.0.1:{server.server_port}'
            try:
                self.assertEqual(self.json('/api/replays')['runs'], [])
                self.json('/api/reset', {'mode':'manual','manual_left_m_s':.4,'manual_right_m_s':.5})
                self.assertTrue(self.json('/api/step', {'ticks':100})['recording'])
                self.assertFalse(self.json('/api/stop', {})['recording'])
                runs = self.json('/api/replays')['runs']
                self.assertEqual(len(runs), 1)
                self.assertEqual(runs[0]['source'], 'simulation')
                self.assertFalse(runs[0]['active'])
                path = '/api/replays/' + runs[0]['id']
                record = self.json(path)
                self.assertGreater(record['sample_count'], 4)
                self.assertGreater(record['frame_count'], 1)
                self.assertTrue(record['samples'][-1]['estimate'])
                self.assertNotEqual(record['samples'][0]['pose'], record['samples'][-1]['pose'])
                index = record['frames'][0]['index']
                with self.run_request(f'{path}/frames/{index}') as response:
                    self.assertEqual(len(response.read()), 4800)
                self.json('/api/reset', {'mode':'demo'})
                self.json('/api/step', {'ticks':2})
                self.assertEqual(len(self.json('/api/replays')['runs']), 2)
                request = Request(self.url + path, headers={'Sec-Fetch-Site': 'cross-site'})
                with self.assertRaises(HTTPError) as denied:
                    urlopen(request, timeout=5)
                self.assertEqual(denied.exception.code, 403)
                denied.exception.close()
            finally:
                server.shutdown()
                thread.join(3)
                server.server_close()
