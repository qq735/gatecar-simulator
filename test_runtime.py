"""Narrow checks for differential motion, controller boundaries and the HTTP interface."""
from pathlib import Path
import base64,json,math,tempfile,threading,unittest,urllib.request
import numpy as np
from differential import DT,Simulator,integrate_pose
from track import Track


def make_track(directory):
    points=[]
    for t in np.linspace(-math.pi/2,3*math.pi/2,1000):points.append([2+math.cos(t),2+math.sin(t)])
    data=dict(units='m',title='test-circle',room=dict(vertices=[[0,0],[4,0],[4,4],[0,4]]),
              road_width_m=.45,route=dict(points=points,closed=True),start=dict(x_m=2,y_m=1,yaw_deg=0),features=[])
    p=Path(directory)/'test.json';p.write_text(json.dumps(data),encoding='utf8');return Track(p)


class DifferentialTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.track=make_track(self.tmp.name);self.sim=Simulator(self.track)
    def tearDown(self):self.sim.close();self.tmp.cleanup()
    def test_straight_reverse_and_sideways_constraint(self):
        x,y,a,w=integrate_pose(0,0,0,.7,.7,.155,1)
        self.assertAlmostEqual(x,.7);self.assertAlmostEqual(y,0);self.assertAlmostEqual(w,0)
        x,y,_,_=integrate_pose(0,0,0,-.7,-.7,.155,1)
        self.assertAlmostEqual(x,-.7);self.assertAlmostEqual(y,0)
        # Equal/opposite rear wheels rotate around the rear axle midpoint.
        x,y,a,w=integrate_pose(0,0,0,-.5,.5,.155,.1)
        self.assertAlmostEqual(x,0);self.assertAlmostEqual(y,0);self.assertGreater(a,0)
    def test_wheel_difference_controls_yaw(self):
        x,y,a,w=integrate_pose(0,0,0,.2,.8,.155,.2)
        self.assertAlmostEqual(w,.6/.155);self.assertGreater(y,0)
        self.assertAlmostEqual(y,(.5/w)*(1-math.cos(a)))
    def test_fixed_step_is_batch_independent(self):
        b=Simulator(self.track)
        try:
            cfg=dict(mode='manual',manual_left_m_s=.3,manual_right_m_s=.5)
            self.sim.reset(cfg);b.reset(cfg)
            for _ in range(100):self.sim.step(1)
            b.step(100);self.assertEqual(self.sim.telemetry(),b.telemetry())
        finally:b.close()
    def test_sensor_interface_contains_no_route_truth(self):
        self.sim.step(1);s=self.sim.sensors()
        self.assertEqual(len(s['camera_gray']),4800)
        self.assertFalse({'x','y','x_m','y_m','yaw','progress','route','target','feature'}&set(s))
    def test_python_import_and_stop_on_error(self):
        code=b'''def step(s,state):
 assert not {'x_m','y_m','progress','route'} & s.keys()
 return {'left_speed_m_s':.2,'right_speed_m_s':.6,'enabled':True}
'''
        self.sim.import_python('controller.py',code);self.sim.step(20)
        self.assertGreater(self.sim.yawrate,0);self.assertGreater(self.sim.vr,self.sim.vl)
        self.sim.import_python('bad.py',b'def step(s,state): raise ValueError("test")')
        s=self.sim.step(1);self.assertEqual(s['status'],'stopped');self.assertEqual(self.sim.vl,0)
    def test_timeout_and_invalid_steering_do_not_fake_diffdrive(self):
        for source in(b'def step(s,state):\n while True: pass',b'def step(s,state): return {"steer_deg":3}'):
            self.sim.import_python('bad.py',source);result=self.sim.step(1)
            self.assertEqual(result['status'],'stopped');self.assertTrue(result['error'])
    def test_failed_import_keeps_prior_controller(self):
        self.sim.import_python('ok.py',b'def step(s,state): return {"enabled":True}')
        old=self.sim.controller
        with self.assertRaises(SyntaxError):self.sim.import_python('bad.py',b'this is not valid python!')
        self.assertIs(self.sim.controller,old)
    def test_demo_completes_circle(self):
        for _ in range(300):
            self.sim.step(200)
            if self.sim.status=='completed':break
        self.assertEqual(self.sim.status,'completed')
        self.assertGreater(self.sim.progress-self.sim.start_progress,self.track.length-.1)
    def test_rule_profile_does_not_claim_CAD_changed(self):
        self.sim.reset(dict(profile='rule150'));self.assertEqual(self.sim.config['wheelbase_m'],.15)
        self.sim.reset(dict(profile='cad137'));self.assertEqual(self.sim.config['wheelbase_m'],.137)


class HttpTests(unittest.TestCase):
    def test_http_state_track_and_import(self):
        from server import Server
        with tempfile.TemporaryDirectory()as d:
            server=Server(('127.0.0.1',0),make_track(d));t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}'
                with urllib.request.urlopen(url+'/api/track')as r:self.assertIn('road',json.load(r))
                code=b'def step(s,state): return {"left_speed_m_s":.3,"right_speed_m_s":.4,"enabled":True}'
                data=json.dumps(dict(filename='mine.py',base64=base64.b64encode(code).decode())).encode()
                req=urllib.request.Request(url+'/api/import',data=data,headers={'Content-Type':'application/json'})
                with urllib.request.urlopen(req)as r:self.assertEqual(json.load(r)['config']['mode'],'user_code')
            finally:server.shutdown();server.server_close();t.join(2)

if __name__=='__main__':unittest.main()
