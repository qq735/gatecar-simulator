import copy
from pathlib import Path
import math
import numpy as np
import pytest
from gatecar_plugins.scenario_plugins import manifest
from gatecar_plugins.engines.legacy_app import UnifiedSimulator
from integrations.plugin_courses import scene_data,prepare_scene
from integrations.gate_task import GateTask
from track import Track

ROOT=Path(__file__).resolve().parents[2]

def layout():
    objects=[dict(id='start',type='start',x=.5,y=1.,angle=0),
        dict(id='g1',type='gate',x=1.3,y=1.,angle=0,width=.36,height=.36),
        dict(id='g2',type='gate',x=3.,y=2.5,angle=90,width=.36,height=.36),
        dict(id='c1',type='cylinder',x=2.,y=1.6,radius=.1,height=.2),
        dict(id='m1',type='grid',x=2.,y=3.,angle=0,length=.5,width=.33,pitch=.008),
        dict(id='b1',type='bump',x=1.,y=2.5,radius=.125,height=.015)]
    return dict(schema='gatecar.scenario.v1',id='open-test',name='开放场地',map=dict(version=1,name='开放场地',environment='open_field',width=4,height=3.65,objects=objects,gate_order=['g1','g2']))

def test_open_field_has_no_white_loop_and_preserves_export_contract():
    item=manifest(layout());assert item['map']['environment']=='open_field'
    data=scene_data(item);track=prepare_scene(data)
    assert not track.closed and track.data['road_color']==track.data['background_color']
    assert track.road.area==pytest.approx(4*3.65)
    assert (track.surface(np.array([.5,3.5]),np.array([1.5,3.2]))<128).all()
    assert {f['kind'] for f in track.features}>={'gate','obstacle','grid','bump'}
    assert all(f['color']=='#f5f5ef' for f in track.features if f['kind'] in ('gate','obstacle'))
    old=layout();old['map'].pop('environment')
    assert manifest(old)['map'].get('environment') is None
    assert scene_data(old).get('environment') is None  # Existing white-track maps keep their contract.

def test_camera_sees_elevated_white_cylinder_instead_of_a_white_road():
    data=scene_data(layout());track=prepare_scene(data)
    # The elevated cylinder occupies pixels above its ground footprint.
    image,_,_=track.camera(1.5,1.6,0,0,np.random.default_rng(0))
    without=copy.deepcopy(data);without['features']=[f for f in without['features'] if f['id']!='c1']
    control=prepare_scene(without).camera(1.5,1.6,0,0,np.random.default_rng(0))[0]
    assert np.count_nonzero(image>128)>np.count_nonzero(control>128)+20
    assert (image<128).any()

def test_camera_gate_opening_matches_declared_clear_width_and_height():
    from integrations.field_camera import foreground
    from types import SimpleNamespace
    gate=dict(kind='gate',id='g',centre=[1,0],heading_rad=0,width_m=.36,height_m=.36,frame_thickness_m=.05)
    track=SimpleNamespace(features=[gate]);ray=np.ones(1);dark=np.full(1,26.);far=np.full(1,np.inf)
    for y,expected in ((0,26),(.17,26),(-.17,26),(.205,240),(-.205,240)):
        image=foreground(track,(0,y,.2),(ray,ray*0,ray*0),far,dark)
        assert image[0]==expected
    assert foreground(track,(0,0,.385),(ray,ray*0,ray*0),far,dark)[0]==240

@pytest.mark.parametrize('model',['differential','front_steer'])
def test_open_field_does_not_stop_for_route_distance_or_floor_boundary(model):
    sim=UnifiedSimulator(Track(ROOT/'threewheel/data/course.json'))
    try:
        sim.reset(dict(drive_model=model))
        sim.load_scene(scene_data(layout()),'open-test')
        sim.reset(dict(mode='manual',manual_left_m_s=.2,manual_right_m_s=.2))
        sim.kernel.x=-1.;sim.kernel.y=-1.;sim.kernel.yaw=0
        state=sim.step(20)
        assert state['state']['time_s']==pytest.approx(.1)
        assert state['status']=='running'
        assert state['gate_task']['active_gate_id'] in ('g1','g2')
        sim.reset(dict(mode='manual'))
        assert sim.snapshot()['state']['time_s']==0
    finally:sim.close()

def test_blackout_removes_actual_magnetic_excitation_and_reset_restores_seed():
    sim=UnifiedSimulator(Track(ROOT/'threewheel/data/course.json'))
    try:
        sim.reset(dict(drive_model='front_steer'))
        data=scene_data(layout());data['mission'].update(switch_interval_s=[.1,.1],blackout_probability=1,blackout_s=[.5,.5])
        sim.load_scene(data,'open-test');sim.reset(dict(mode='manual',manual_left_m_s=0,manual_right_m_s=0,legacy_settings=dict(noise_adc=0,sensor_delay_ms=0)))
        first=sim.gate_task.snapshot()['active_gate_id']
        sim.step(30)
        assert sim.gate_task.snapshot()['blackout']
        assert sim.legacy.last_adc==[15,15]
        sim.reset(dict(mode='manual'))
        assert sim.gate_task.snapshot()['active_gate_id']==first
    finally:sim.close()

def test_random_switch_hold_full_body_pass_and_inactive_penalty():
    gates=[f for f in scene_data(layout())['features'] if f['kind']=='gate']
    task=GateTask(gates,dict(switch_interval_s=[.1,.1],blackout_probability=0,hold_probability=1),7,[0,0,0])
    first=task.active;task.before_sample(.1)
    assert task.active!=first  # May switch before any pass.
    gate=gates[task.active];x,y=gate['centre'];a=gate['heading_rad'];t=(math.cos(a),math.sin(a))
    task.last_pose=[x-.3*t[0],y-.3*t[1],a]
    task.advance(.2,[x+.01*t[0],y+.01*t[1],a]);assert not task.passes
    task.advance(.3,[x+.3*t[0],y+.3*t[1],a]);assert len(task.passes)==1
    assert task.active==gates.index(gate) and task.passes[0]['powered']
    assert task.events[-1]['event']=='hold'
    for time in (1,2):
        inactive=next(f for i,f in enumerate(gates) if i!=task.active)
        x,y=inactive['centre'];a=inactive['heading_rad'];t=(math.cos(a),math.sin(a))
        task.last_pose=[x-.3*t[0],y-.3*t[1],a]
        task.advance(time,[x+.01*t[0],y+.01*t[1],a])
        task.advance(time+.1,[x+.3*t[0],y+.3*t[1],a])
    assert task.penalty_s==30
