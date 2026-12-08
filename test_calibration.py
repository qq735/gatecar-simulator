import unittest
from pathlib import Path
from differential import Simulator
from track import Track


class CalibrationAndScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.track=Track(Path(__file__).with_name('data')/'course.json')

    def setUp(self):
        self.sim=Simulator(self.track)
        self.addCleanup(self.sim.close)

    def test_real_map_collision_presets_stop_and_report(self):
        for scene,kind in [('brick','brick'),('brick_oblique','brick'),('wall','wall')]:
            with self.subTest(scene=scene):
                self.sim.prepare_collision_test(scene,4.)
                result=self.sim.step(300)
                self.assertEqual(result['status'],'collision')
                self.assertEqual(result['collision']['kind'],kind)
                self.assertGreater(result['collision']['speed_m_s'],2.)
                self.assertTrue(self.track.room.covers(self.sim.body_shape()))
                self.assertEqual(self.sim.brick_contacts(),[])
                self.assertEqual(result['state']['speed_m_s'],0.)

    def test_camera_reports_capture_time_after_transport_delay(self):
        self.sim.reset(dict(camera_delay_ms=35))
        self.sim.step(7)
        self.assertEqual(self.sim.camera_frame_id,0)
        self.sim.step(1)
        self.assertEqual(self.sim.camera_frame_id,1)
        self.assertEqual(self.sim.camera_capture_time_s,0.)
        self.sim.step(4)
        self.assertEqual(self.sim.camera_frame_id,2)
        self.assertEqual(self.sim.camera_capture_time_s,.020)

    def test_manual_deadzone_prevents_unrealistic_creep(self):
        self.sim.reset(dict(mode='manual',manual_left_m_s=.1,manual_right_m_s=1.,motor_deadzone=.1))
        self.sim.step(10)
        self.assertEqual(self.sim.vl,0.)
        self.assertGreater(self.sim.vr,0.)
