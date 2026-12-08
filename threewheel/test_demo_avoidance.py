"""Regression cases for a real detour and contact-safe4m/s motion."""
from pathlib import Path
import hashlib,json,math,time,unittest
import numpy as np
from track import Track
from differential import Simulator

ROOT=Path(__file__).resolve().parent


class DemoAvoidanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.track=Track(ROOT/'data/course.json')

    def test_four_metre_limit_and_reject_above(self):
        s=Simulator(self.track)
        try:
            s.reset(dict(speed_m_s=4,manual_left_m_s=4,manual_right_m_s=-4,max_wheel_speed_m_s=4))
            for key in('speed_m_s','max_wheel_speed_m_s'):
                with self.assertRaises(ValueError):s.reset({key:4.01})
        finally:s.close()

    def test_manual_four_metre_contact_stops_before_overlap(self):
        brick=next(f for f in self.track.features if f['kind']=='brick')
        h=brick['heading_rad'];p=np.asarray(brick['centre'])-.8*np.array([math.cos(h),math.sin(h)])
        s=Simulator(self.track)
        try:
            s.reset(dict(mode='manual',manual_left_m_s=4,manual_right_m_s=4,motor_tau_s=0))
            s.x,s.y=p;s.yaw=h
            for _ in range(200):
                s.step(1)
                if s.status=='collision':break
            self.assertEqual(s.status,'collision');self.assertTrue(s.obstacle_contacts)
            self.assertEqual(s.vl,0);self.assertEqual(s.vr,0)
            self.assertEqual(s.brick_contacts(),[])
            for _,_,_,obstacle in s._bricks:self.assertLess(s.body_shape().intersection(obstacle).area,1e-10)
            pose=s.x,s.y,s.yaw;s.step(100);self.assertEqual(pose,(s.x,s.y,s.yaw))
            (ROOT/'manual_4m_contact_report.json').write_text(json.dumps(dict(
                status='PASS_CONTACT_STOP_BEFORE_OVERLAP',requested_left_m_s=4,requested_right_m_s=4,
                simulation_time_s=s.tick*.005,final_pose=[s.x,s.y,s.yaw],
                committed_brick_overlap_m2=max(s.body_shape().intersection(b[3]).area for b in s._bricks),
                left_final_m_s=s.vl,right_final_m_s=s.vr,contacts=s.obstacle_contacts,
                maximum_sweep_substep_mm=4),ensure_ascii=False,indent=2),encoding='utf8')
        finally:s.close()

    def test_real_course_demos_detour_without_brick_overlap(self):
        reports=[]
        for speed in(.65,2.,4.):
            s=Simulator(self.track);s.reset(dict(speed_m_s=speed))
            begin=time.perf_counter();avoid_samples=0;max_offroad=0.;max_outside_tolerance=0.
            # A1mm contour tolerance is explicit: the conservative rectangular
            # nose can clip a sub-mm triangular tip at the later S-curve join.
            # Preserve and report its raw outside area; do not modify the map.
            road_with_tolerance=self.track.road.buffer(.001)
            try:
                for _ in range(1800):
                    s.step(10)
                    brick_s=s.demo_path.avoidance[0]['base_progress_m']
                    if s.launch_done and abs(s.demo_progress-brick_s)<.8:
                        body=s.body_shape();max_offroad=max(max_offroad,body.difference(self.track.road).area)
                        max_outside_tolerance=max(max_outside_tolerance,body.difference(road_with_tolerance).area)
                        avoid_samples+=1
                    if s.status in('completed','collision','timeout','stopped'):break
                self.assertEqual(s.status,'completed',(speed,s.error,s.x,s.y))
                self.assertEqual(s.obstacle_contacts,[])
                self.assertGreater(s.minimum_brick_clearance_m,.02)
                self.assertGreater(avoid_samples,0);self.assertLess(max_outside_tolerance,1e-7)
                peak=max(abs(x['speed_m_s'])for x in s.history)
                self.assertLessEqual(peak,4+1e-9)
                elapsed=time.perf_counter()-begin
                report=dict(requested_speed_cap_m_s=speed,status=s.status,simulation_time_s=s.tick*.005,
                            measured_peak_speed_m_s=peak,minimum_conservative_brick_gap_m=s.minimum_brick_clearance_m,
                            obstacle_contacts=s.obstacle_contacts,avoidance_road_outside_area_m2=max_offroad,
                            road_edge_check_tolerance_mm=1,area_outside_tolerated_road_m2=max_outside_tolerance,
                            wall_seconds=elapsed,ticks=s.tick,average_step_compute_ms=elapsed*1000/s.tick,
                            detour=s.demo_path.avoidance)
                reports.append(report)
                if speed==4:(ROOT/'demo_avoidance_4m_trace.csv').write_text(s.csv(),encoding='utf8')
            finally:s.close()
        (ROOT/'demo_avoidance_report.json').write_text(json.dumps(dict(status='PASS_DEMO_AND_CONTACT_SCOPE',
            speed_upper_limit_m_s=4,reports=reports,
            source_map_sha256=hashlib.sha256((ROOT/'data/course.json').read_bytes()).hexdigest(),
            limits=['Known-map demonstration detour is not uploaded camera/inertial user-code validation.',
                    'Curvature and braking envelopes keep most corners below4m/s; reported peak is measured, not assumed4.',
                    'The conservative body at the later S-join is checked with explicit1mm road-edge tolerance; raw outside-area slivers are preserved above.',
                    'Wall-time measurements include test validation and observation overhead, not solely numerical integration.',
                    'Obstacle collision is conservative geometric stopping, not impact dynamics.']),ensure_ascii=False,indent=2),encoding='utf8')
        (ROOT/'speed_avoidance_report.json').write_text((ROOT/'demo_avoidance_report.json').read_text(encoding='utf8'),encoding='utf8')

    def test_user_sensor_boundary_has_no_demo_route(self):
        s=Simulator(self.track)
        try:
            sensor=s.sensors()
            self.assertFalse({'route','obstacle','feature','progress','demo_avoidance','x_m','y_m','yaw'}&set(sensor))
        finally:s.close()

if __name__=='__main__':unittest.main()
