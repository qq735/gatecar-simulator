"""Regression checks for whole-vehicle continuous planar collision stopping."""
import math
import time
import unittest

from shapely.geometry import Point, Polygon, box
from collision import CollisionWorld, body_shape, footprint_info, integrate_pose

CONFIG = dict(wheelbase_m=.137, track_width_m=.155,
              rear_wheel_diameter_m=.064, front_wheel_diameter_m=.058)


def brick(x, y, *, length=.02, width=.02, ident='brick-test', heading=0):
    return dict(kind='brick', id=ident, centre=[x, y], length_m=length,
                width_m=width, heading_rad=heading)


class FootprintTests(unittest.TestCase):
    def test_cad_nose_concavity_and_rear_tyres(self):
        shape=body_shape((0,0,0),CONFIG)
        self.assertTrue(shape.covers(Point(0,.085)))
        self.assertFalse(shape.covers(Point(.17,.07)))
        self.assertTrue(shape.covers(Point(.17,.025)))
        bounds=shape.bounds
        self.assertAlmostEqual(bounds[0],-.032,places=5)
        self.assertAlmostEqual(bounds[1],-.091,places=5)
        self.assertAlmostEqual(bounds[3],.091,places=5)
        self.assertGreaterEqual(bounds[2],.179-1e-7)
        self.assertIn('silhouettes',footprint_info(CONFIG)['source'])
    def test_profile_and_wheel_dimensions_change_footprint(self):
        cfg=dict(CONFIG,track_width_m=.24,rear_wheel_diameter_m=.08,
                 front_wheel_diameter_m=.1,wheelbase_m=.15)
        shape=body_shape((0,0,0),cfg)
        self.assertAlmostEqual(shape.bounds[0],-.04)
        self.assertAlmostEqual(shape.bounds[1],-.1335)
        self.assertAlmostEqual(shape.bounds[2],.2)
    def test_rotated_shape_keeps_rear_axle_reference(self):
        straight=body_shape((0,0,0),CONFIG)
        rotated=body_shape((1,2,math.pi/2),CONFIG)
        self.assertAlmostEqual(rotated.area,straight.area)
        self.assertAlmostEqual(rotated.bounds[0],1-straight.bounds[3])
        self.assertAlmostEqual(rotated.bounds[3],2+straight.bounds[2])


class SweepTests(unittest.TestCase):
    def world(self,features=(),room=None):
        return CollisionWorld(room if room is not None else box(-5,-5,5,5),features)
    def assert_safe(self,world,result):
        shape=body_shape(result['pose'],CONFIG)
        self.assertTrue(world.room.covers(shape))
        self.assertEqual(world.brick_contacts(result['pose'],CONFIG),[])
        for _,_,_,obstacle in world.bricks:
            self.assertLess(shape.intersection(obstacle).area,1e-14)
    def test_four_metre_motion_cannot_skip_a_thin_brick(self):
        world=self.world([brick(.8,0,length=.00001,width=.04)])
        start=(0,0,0)
        # Both start and final full footprints are clear: endpoint-only fails.
        self.assertEqual(world.brick_contacts(start,CONFIG),[])
        self.assertEqual(world.brick_contacts((2,0,0),CONFIG),[])
        result=world.sweep(start,4,4,.155,.5,CONFIG)
        self.assertEqual(result['collision']['id'],'brick-test')
        self.assertEqual(result['collision']['kind'],'brick')
        self.assertLess(result['fraction'],.4)
        self.assertAlmostEqual(result['collision']['point'][0],.799995,places=5)
        self.assert_safe(world,result)
    def test_pure_rotation_hits_between_clear_endpoints(self):
        world=self.world([brick(.105,.105,length=.007,width=.007)])
        dt=(math.pi/2)/(.8/.155)
        self.assertEqual(world.brick_contacts((0,0,0),CONFIG),[])
        self.assertEqual(world.brick_contacts((0,0,math.pi/2),CONFIG),[])
        result=world.sweep((0,0,0),-.4,.4,.155,dt,CONFIG)
        self.assertIsNotNone(result['collision'])
        self.assertGreater(result['fraction'],0)
        self.assertLess(result['fraction'],1)
        self.assertAlmostEqual(result['pose'][0],0)
        self.assertAlmostEqual(result['pose'][1],0)
        self.assert_safe(world,result)
    def test_body_hits_wall_while_reference_is_inside(self):
        world=self.world(room=box(0,0,2,2))
        result=world.sweep((.5,.1,0),.5,-.5,.155,.24,CONFIG)
        self.assertEqual(result['collision']['kind'],'wall')
        self.assertTrue(result['collision']['id'].startswith('wall-'))
        self.assertAlmostEqual(result['collision']['point'][1],0)
        self.assertTrue(world.room.contains(Point(result['pose'][:2])))
        self.assert_safe(world,result)
    def test_concave_room_notch_cannot_be_crossed(self):
        room=Polygon([(0,0),(3,0),(3,3),(2,3),(2,1),(1,1),(1,3),(0,3)])
        world=self.world(room=room)
        start=(.5,1.5,0)
        self.assertTrue(room.covers(body_shape(start,CONFIG)))
        self.assertTrue(room.covers(body_shape((2.5,1.5,0),CONFIG)))
        result=world.sweep(start,4,4,.155,.5,CONFIG)
        self.assertEqual(result['collision']['kind'],'wall')
        self.assertLess(result['pose'][0],1)
        self.assert_safe(world,result)
    def test_rear_wheel_contact_outside_chassis_width(self):
        world=self.world([brick(.02,.09,length=.004,width=.004)])
        result=world.sweep((-.1,0,0),.5,.5,.155,.2,CONFIG)
        self.assertEqual(result['collision']['part'],'rear_left_wheel')
        self.assert_safe(world,result)
    def test_earliest_obstacle_wins_not_feature_order(self):
        world=self.world([brick(1.3,0,ident='later'),brick(.5,0,ident='first')])
        result=world.sweep((0,0,0),4,4,.155,.5,CONFIG)
        self.assertEqual(result['collision']['id'],'first')
        self.assert_safe(world,result)
    def test_exact_touch_can_reverse_away(self):
        shape=body_shape((0,0,0),CONFIG)
        front=shape.bounds[2]
        world=self.world([brick(front+.01,0,length=.02,width=.1)])
        result=world.sweep((0,0,0),-.3,-.3,.155,.1,CONFIG)
        self.assertIsNone(result['collision'])
        self.assertAlmostEqual(result['pose'][0],-.03)
        self.assert_safe(world,result)
    def test_touch_into_obstacle_stops_and_initial_overlap_reports(self):
        front=body_shape((0,0,0),CONFIG).bounds[2]
        world=self.world([brick(front+.01,0,length=.02,width=.1)])
        result=world.sweep((0,0,0),.3,.3,.155,.1,CONFIG)
        self.assertIsNotNone(result['collision'])
        self.assertLess(result['fraction'],1e-5)
        overlap=world.sweep((.01,0,0),0,0,.155,.1,CONFIG)
        self.assertTrue(overlap['collision']['initial_overlap'])
        self.assertEqual(overlap['fraction'],0)
    def test_clear_arc_matches_exact_drive_integrator(self):
        world=self.world()
        start=(1,1,.4)
        result=world.sweep(start,.2,.8,.155,.005,CONFIG)
        self.assertIsNone(result['collision'])
        self.assertEqual(result['pose'],integrate_pose(start,.2,.8,.155,.005))
        self.assertEqual(result['fraction'],1)
    def test_stationary_clear_and_wall_touch(self):
        world=self.world(room=box(-1,-1,1,1))
        self.assertIsNone(world.sweep((0,0,0),0,0,.155,.005,CONFIG)['collision'])
        world=self.world(room=box(-1,-.091,1,1))
        self.assertEqual(world.sweep((0,0,0),0,0,.155,.005,CONFIG)['collision']['kind'],'wall')
    def test_far_inside_fast_path(self):
        world=self.world([brick(4,4)])
        start=time.perf_counter()
        pose=(0,0,0)
        for _ in range(200):
            result=world.sweep(pose,.1,.1,.155,.005,CONFIG)
            pose=result['pose']
        elapsed=time.perf_counter()-start
        self.assertIsNone(result['collision'])
        self.assertLess(elapsed,1.)
    def test_invalid_motion_rejected(self):
        world=self.world()
        for args in [((0,0,0),1,1,0,.1),((0,0,0),1,1,.155,-1),((0,0,float('nan')),1,1,.155,.1)]:
            with self.assertRaises(ValueError):world.sweep(*args,CONFIG)


if __name__=='__main__':unittest.main()
