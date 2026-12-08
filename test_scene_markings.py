from pathlib import Path
import math,unittest
import numpy as np
from track import Track
from differential import Simulator


class SceneMarkingTests(unittest.TestCase):
    def setUp(self):self.track=Track(Path(__file__).parent/'data/course.json')
    def test_zebra_reaches_camera_without_ground_truth_flag(self):
        stripe=next(f for f in self.track.features if f['kind']=='zebra')
        h=stripe['heading_rad'];p=np.array(stripe['centre'])-.35*np.array([math.cos(h),math.sin(h)])
        image,_,_=self.track.camera(*p,h,0,np.random.default_rng(7))
        features=self.track.features
        try:
            self.track.features=[f for f in features if f['kind']!='zebra']
            plain,_,_=self.track.camera(*p,h,0,np.random.default_rng(7))
        finally:self.track.features=features
        count=int(np.sum((plain>128)&(image<30)))
        self.assertGreater(count,5)
        self.assertFalse(any('stripe'in k or'zebra'in k for k in Simulator(self.track).sensors()))
    def test_manual_brick_overlap_stops(self):
        brick=next(f for f in self.track.features if f['kind']=='brick')
        h=brick.get('heading_rad',0);p=np.array(brick['centre'])-.6*np.array([math.cos(h),math.sin(h)])
        sim=Simulator(self.track)
        try:
            sim.reset(dict(mode='manual',manual_left_m_s=.5,manual_right_m_s=.5,motor_tau_s=0))
            sim.x,sim.y=p;sim.yaw=h
            for _ in range(10):
                sim.step(100)
                if sim.status=='collision':break
            self.assertEqual(sim.status,'collision');self.assertTrue(sim.obstacle_contacts)
            self.assertEqual(sim.vl,0);self.assertEqual(sim.vr,0)
        finally:sim.close()

if __name__=='__main__':unittest.main()
