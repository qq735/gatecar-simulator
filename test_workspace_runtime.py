"""Exercise the C/C++ workspace through the HTTP and three-wheel interfaces."""
import base64
import json
from pathlib import Path
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server import Server, WORKSPACE_RUN, WORKSPACE_TEMPLATE
from track import Track
from workspace_controller import FRAME_PIXELS, find_compiler


@unittest.skipUnless(find_compiler(), 'C workspace integration requires a compiler')
class WorkspaceRuntimeTests(unittest.TestCase):
    def setUp(self):
        track = Track(Path(__file__).with_name('data') / 'course.json')
        self.server = Server(('127.0.0.1', 0), track)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(2)
        self.server.server_close()

    def request(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode('utf-8')
        with urlopen(Request(self.url + path, data=data, headers={'Content-Type': 'application/json'}),
                     timeout=45) as response:
            return json.load(response)

    def test_starter_drives_and_failed_build_preserves_it(self):
        files = self.request(WORKSPACE_TEMPLATE)['files']
        opened = self.request(WORKSPACE_RUN, {'files': files, 'config': {'profile': 'rule150'}})
        initial = opened['state']
        self.assertEqual(initial['config']['mode'], 'user_code')
        self.assertEqual(initial['config']['profile'], 'rule150')
        self.assertEqual(len(base64.b64decode(initial['vision']['preview_raw'])), FRAME_PIXELS)

        active = self.request('/api/step', {'ticks': 100})
        self.assertGreater(active['state']['x_m'], initial['state']['x_m'] + .05)
        self.assertEqual(len(base64.b64decode(active['vision']['raw'])), FRAME_PIXELS)
        self.assertEqual(active['vision']['debug']['frame_id'], active['vision']['frame_id'])
        self.assertEqual(len(base64.b64decode(active['vision']['debug']['image_rgb'])), 3 * FRAME_PIXELS)
        self.assertEqual(len(active['camera_gray']), 4800)

        broken = [{'path': 'controller.c', 'text': '#error EXPECTED_BAD_WORKSPACE\n'}]
        with self.assertRaises(HTTPError) as caught:
            self.request(WORKSPACE_RUN, {'files': broken})
        self.assertEqual(caught.exception.code, 400)
        with caught.exception as response:
            self.assertIn('controller.c:1:', json.load(response)['error'])
        resumed = self.request('/api/step', {'ticks': 10})
        self.assertGreater(resumed['state']['time_s'], active['state']['time_s'])
        self.assertEqual(resumed['user_controller']['sha256'], active['user_controller']['sha256'])

        source = b'def step(s, state):\n assert len(s["camera_gray"]) == 4800\n return {"enabled": True}\n'
        self.request('/api/import', {'filename': 'controller.py', 'base64': base64.b64encode(source).decode()})
        legacy = self.request('/api/step', {'ticks': 1})
        self.assertEqual(legacy['status'], 'running')
        self.assertIsNone(legacy['vision'])
