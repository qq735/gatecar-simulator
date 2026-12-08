"""Persistent replay round trips, bounded retention and odometry regressions."""
from pathlib import Path
import json
import math
import tempfile
import threading
import unittest

from replay_store import EncoderGyroOdometry, ReplayStore


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'replays'
        self.store = ReplayStore(self.path)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_round_trip_after_restart_keeps_estimate_separate_from_true_pose(self):
        run = self.store.begin('simulation', '绕砖测试', {'profile': 'cad137'})
        self.assertTrue(run.sample(0, (1, 2, 3), (1.1, 2.2, 3.3), {'left_m_s': .5}))
        self.assertTrue(run.frame(0, 2, 2, 'gray8', bytes([10, 20, 30, 40])))
        self.assertTrue(run.frame(0, 2, 2, 'rgb24', bytes(range(12)), kind='processed'))
        self.assertTrue(run.sample(.5, {'x_m': 2, 'y_m': 3, 'yaw_deg': 4}))
        run.close('completed')
        run.close()
        self.assertFalse(run.sample(1))
        reopened = ReplayStore(self.path)
        try:
            rows = reopened.list()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['source'], 'simulation')
            self.assertEqual(rows[0]['duration_s'], .5)
            self.assertFalse(rows[0]['active'])
            data = reopened.load(run.id)
            self.assertEqual((data['sample_count'], data['frame_count']), (2, 2))
            self.assertEqual(data['close_reason'], 'completed')
            self.assertEqual(data['samples'][0]['pose']['x_m'], 1)
            self.assertEqual(data['samples'][0]['estimate']['x_m'], 1.1)
            self.assertEqual(data['frames'][1]['kind'], 'processed')
            self.assertEqual(reopened.frame(run.id, 0), (bytes([10, 20, 30, 40]), 'gray8'))
            self.assertEqual(reopened.frame(run.id, 1), (bytes(range(12)), 'rgb24'))
        finally:
            reopened.close()

    def test_rate_limits_and_forced_final_sample(self):
        run = self.store.begin('vehicle')
        self.assertTrue(run.sample(0))
        self.assertFalse(run.sample(.005))
        self.assertTrue(run.sample(.005, channels={'status': 'collision'}, force=True))
        self.assertFalse(run.sample(.001, force=True))
        self.assertTrue(run.frame(0, 1, 1, 'gray8', b'a'))
        self.assertFalse(run.frame(.1, 1, 1, 'gray8', b'b'))
        self.assertTrue(run.frame(.1, 1, 1, 'gray8', b'c', kind='processed'))
        self.assertTrue(run.frame(.2, 1, 1, 'gray8', b'd'))
        data = self.store.load(run.id)
        self.assertEqual(data['sample_count'], 2)
        self.assertEqual(data['frame_count'], 3)
        self.assertEqual(data['dropped_samples'], 2)
        self.assertEqual(data['dropped_frames'], 1)

    def test_late_frame_uses_its_capture_time_without_rewinding_samples(self):
        run = self.store.begin('vehicle')
        run.sample(2)
        self.assertTrue(run.frame(1, 1, 1, 'gray8', b'a'))
        self.assertFalse(run.frame(.8, 1, 1, 'gray8', b'b'))
        self.assertTrue(run.frame(.5, 1, 1, 'gray8', b'c', kind='processed'))
        self.assertEqual(self.store.load(run.id)['duration_s'], 2)

    def test_bad_values_and_path_traversal_never_create_files(self):
        with self.assertRaises(ValueError):
            self.store.begin('serial')
        with self.assertRaises(ValueError):
            self.store.begin('vehicle', metadata={'bad': float('nan')})
        run = self.store.begin('vehicle')
        for values in ((-1,), (float('nan'),), (0, {'x_m': 0})):
            with self.assertRaises(ValueError):
                run.sample(*values)
        with self.assertRaises(ValueError):
            run.sample(0, channels={'too_large': 'x' * 20000})
        for args in ((0, 2, 2, 'gray8', b'a'), (0, 0, 2, 'gray8', b'a'),
                     (0, 1, 1, 'jpeg', b'not jpeg'), (0, 1, 1, 'gif', b'a')):
            with self.assertRaises(ValueError):
                run.frame(*args)
        for ident in ('../outside', '/tmp', 'a' * 31, 'A' * 32):
            with self.assertRaises(ValueError):
                self.store.load(ident)
        with self.assertRaises(KeyError):
            self.store.frame(run.id, 99)
        self.assertEqual(self.store.load(run.id)['sample_count'], 0)

    def test_jpeg_bytes_are_retained_without_transcoding(self):
        run = self.store.begin('vehicle')
        image = b'\xff\xd8opaque-jpeg-payload\xff\xd9'
        self.assertTrue(run.frame(0, 188, 120, 'jpeg', image))
        self.assertEqual(self.store.frame(run.id, 0), (image, 'jpeg'))

    def test_count_retention_removes_only_old_closed_runs(self):
        self.store.close()
        self.store = ReplayStore(self.path, max_runs=2)
        unrelated = self.path / 'user-notes'
        unrelated.mkdir()
        (unrelated / 'keep.txt').write_text('keep', encoding='utf-8')
        old = self.store.begin('simulation')
        old.sample(0)
        old.close()
        live = self.store.begin('vehicle')
        newest = self.store.begin('simulation')
        self.assertFalse((self.path / old.id).exists())
        self.assertEqual({row['id'] for row in self.store.list()}, {live.id, newest.id})
        self.assertTrue((unrelated / 'keep.txt').is_file())
        with self.assertRaises(RuntimeError):
            self.store.begin('simulation')

    def test_byte_and_per_run_caps_keep_active_recordings_and_telemetry(self):
        self.store.close()
        self.store = ReplayStore(self.path, max_bytes=12000, max_run_bytes=6500,
                                 sample_hz=1000, frame_hz=1000, max_frames=2)
        run = self.store.begin('vehicle')
        self.assertTrue(run.frame(0, 32, 32, 'gray8', bytes(1024)))
        self.assertTrue(run.frame(.1, 32, 32, 'gray8', bytes(1024)))
        self.assertFalse(run.frame(.2, 32, 32, 'gray8', bytes(1024)))
        self.assertTrue(run.sample(.3, channels={'still_recording': True}))
        for index in range(50):
            run.sample(1 + index, channels={'payload': 'x' * 200})
        self.assertTrue(run.closed)
        actual = sum(path.stat().st_size for path in self.path.rglob('*') if path.is_file())
        self.assertLessEqual(actual, 12000)
        self.assertLessEqual(self.store.load(run.id)['bytes'], 6500)
        self.assertEqual(self.store.load(run.id)['close_reason'], 'storage_limit')

    def test_duration_and_sample_caps_close_cleanly(self):
        self.store.close()
        self.store = ReplayStore(self.path, max_samples=2, max_duration_s=1)
        run = self.store.begin('vehicle')
        run.sample(0)
        run.sample(.1)
        self.assertFalse(run.sample(.2))
        self.assertEqual(self.store.load(run.id)['close_reason'], 'storage_limit')
        another = self.store.begin('simulation')
        another.sample(0)
        self.assertFalse(another.sample(1.1))
        self.assertEqual(self.store.load(another.id)['duration_s'], 1)
        self.assertEqual(self.store.load(another.id)['close_reason'], 'duration_limit')

    def test_interrupted_recording_recovers_complete_jsonl_records(self):
        run = self.store.begin('vehicle')
        run.sample(0, estimate=(0, 0, 0))
        run.sample(.02, estimate=(.01, 0, 0))
        run.frame(.02, 1, 1, 'gray8', b'a')
        # Simulate termination after writing a partial final line and before
        # the periodically checkpointed manifest receives its latest counts.
        run._samples.close()
        run._frames.close()
        run.closed = True
        self.store._active.pop(run.id)
        with (self.path / run.id / 'samples.jsonl').open('ab') as stream:
            stream.write(b'{"time_s":0.03')
        recovered = ReplayStore(self.path)
        try:
            data = recovered.load(run.id)
            self.assertEqual((data['sample_count'], data['frame_count']), (2, 1))
            self.assertEqual(data['status'], 'interrupted')
            self.assertFalse(data['active'])
            self.assertEqual(data['close_reason'], 'process_restart')
            self.assertEqual(data['duration_s'], .02)
        finally:
            recovered.close()

    def test_concurrent_run_writes_and_reads_have_no_torn_records(self):
        errors = []
        runs = [self.store.begin('vehicle', f'worker-{index}') for index in range(4)]

        def writer(run):
            try:
                for index in range(30):
                    run.sample(index * .02, estimate=(index, 0, 0))
                    if index % 10 == 0:
                        run.frame(index * .02, 1, 1, 'gray8', bytes([index]))
                    self.store.list()
                    self.store.load(run.id)
                run.close('completed')
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(run,)) for run in runs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertFalse(errors)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        for run in runs:
            data = self.store.load(run.id)
            self.assertEqual((data['sample_count'], data['frame_count']), (30, 3))
            self.assertEqual([frame['index'] for frame in data['frames']], [0, 1, 2])


class OdometryTests(unittest.TestCase):
    def test_straight_and_reverse(self):
        for speed in (1., -.5):
            odom = EncoderGyroOdometry()
            self.assertEqual(odom.update(0, speed, speed, 0), [0, 0, 0])
            for index in range(1, 11):
                pose = odom.update(index / 10, speed, speed, 0)
            self.assertAlmostEqual(pose[0], speed)
            self.assertAlmostEqual(pose[1], 0)
            self.assertAlmostEqual(pose[2], 0)

    def test_positive_left_turn_matches_circular_arc(self):
        odom = EncoderGyroOdometry()
        left, right = .5 - .155 / 2, .5 + .155 / 2
        gyro = math.degrees(1.)
        for index in range(101):
            pose = odom.update(index / 100, left, right, gyro)
        self.assertAlmostEqual(pose[0], .5 * math.sin(1), places=10)
        self.assertAlmostEqual(pose[1], .5 * (1 - math.cos(1)), places=10)
        self.assertAlmostEqual(pose[2], gyro, places=10)

    def test_on_spot_turn_and_fusion_weight(self):
        odom = EncoderGyroOdometry(gyro_weight=.8)
        odom.update(0, -.1, .1, 0)
        pose = odom.update(.1, -.1, .1, 0)
        self.assertEqual(pose[:2], [0, 0])
        self.assertAlmostEqual(pose[2], math.degrees(.2 / .155 * .2 * .1))
        gyro_only = EncoderGyroOdometry(gyro_weight=1)
        gyro_only.update(0, -.1, .1, -90)
        self.assertAlmostEqual(gyro_only.update(.1, -.1, .1, -90)[2], -9)

    def test_irregular_intervals_and_linear_acceleration(self):
        odom = EncoderGyroOdometry()
        for timestamp in (0, .03, .11, .2, .39, .6, .79, 1.):
            pose = odom.update(timestamp, timestamp, timestamp, 0)
        self.assertAlmostEqual(pose[0], .5)
        self.assertEqual(pose[1:], [0, 0])

    def test_duplicates_late_packets_gaps_and_device_restart_do_not_jump(self):
        odom = EncoderGyroOdometry()
        odom.update(0, 1, 1, 0)
        self.assertAlmostEqual(odom.update(.1, 1, 1, 0)[0], .1)
        self.assertAlmostEqual(odom.update(.1, 100, 100, 0)[0], .1)
        self.assertAlmostEqual(odom.update(.05, 100, 100, 0)[0], .1)
        self.assertAlmostEqual(odom.update(.2, 1, 1, 0)[0], .2)
        self.assertAlmostEqual(odom.update(10, 1, 1, 0)[0], .2)
        self.assertAlmostEqual(odom.update(10.1, 1, 1, 0)[0], .3)
        self.assertAlmostEqual(odom.update(0, 1, 1, 0)[0], .3)
        self.assertAlmostEqual(odom.update(.1, 1, 1, 0)[0], .4)
        self.assertEqual(odom.reset((2, 3, 90)), [2, 3, 90])
        self.assertEqual(odom.update(0, 1, 1, 0), [2, 3, 90])
        self.assertAlmostEqual(odom.update(.1, 1, 1, 0)[1], 3.1)

    def test_invalid_data_does_not_poison_next_update(self):
        odom = EncoderGyroOdometry()
        odom.update(0, 1, 1, 0)
        for args in ((.1, float('nan'), 1, 0), (-1, 1, 1, 0), (.1, 1, 1, float('inf'))):
            with self.assertRaises(ValueError):
                odom.update(*args)
        self.assertAlmostEqual(odom.update(.1, 1, 1, 0)[0], .1)
        for kwargs in ({'track_width_m': 0}, {'gyro_weight': 1.1}, {'max_gap_s': 0}):
            with self.assertRaises(ValueError):
                EncoderGyroOdometry(**kwargs)


if __name__ == '__main__':
    unittest.main()
