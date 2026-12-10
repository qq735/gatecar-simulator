"""Compile explicit open fields without manufacturing a visible guide line."""
import math
import numpy as np


def compile_field(item):
    layout=item['map'];objects={o['id']:o for o in layout['objects']}
    start=next(o for o in objects.values() if o['type']=='start')
    vertices=[[0,0],[layout['width'],0],[layout['width'],layout['height']],[0,layout['height']]]
    # Only a layout demonstration. The actual task chooses powered gates
    # independently; neither this route nor the target ID enters user sensors.
    anchors=[[start['x'],start['y']]];features=[]
    for uid in layout['gate_order']:
        o=objects[uid];a=math.radians(o['angle']);t=np.array([math.cos(a),math.sin(a)])
        centre=np.array([o['x'],o['y']])
        anchors.extend([(centre-.35*t).tolist(),centre.tolist(),(centre+.35*t).tolist()])
        features.append(dict(kind='gate',id=uid,label=uid,centre=centre.tolist(),heading_rad=a,
                             width_m=o['width'],height_m=o['height'],length_m=.05,frame_thickness_m=.05,color='#f5f5ef'))
        n=np.array([-t[1],t[0]])
        for sign in (-1,1):
            features.append(dict(kind='obstacle',id=f'{uid}-post-{sign}',centre=(centre+sign*(o['width']/2+.025)*n).tolist(),
                heading_rad=a,length_m=.05,width_m=.05,height_m=o['height'],collision_only=True,color='#f5f5ef'))
    for o in objects.values():
        base=dict(id=o['id'],centre=[o['x'],o['y']],heading_rad=math.radians(o.get('angle',0)))
        if o['type']=='cylinder':
            features.append(dict(base,kind='obstacle',radius_m=o['radius'],height_m=o['height'],
                length_m=2*o['radius'],width_m=2*o['radius'],color='#f5f5ef'))
        elif o['type']=='grid':
            features.append(dict(base,kind='grid',length_m=o['length'],width_m=o['width'],pitch_m=o['pitch'],height_m=.003,color='#a8adb0'))
        elif o['type']=='bump':
            features.append(dict(base,kind='bump',radius_m=o['radius'],height_m=o['height'],color='#132b4a'))
    points=[]
    for a,b in zip(anchors,anchors[1:]):
        points.extend(np.linspace(a,b,max(2,math.ceil(math.dist(a,b)/.025)),endpoint=False).tolist())
    points.append(anchors[-1])
    return dict(units='m',title=item['name'],environment='open_field',room=dict(vertices=vertices),
        road_width_m=.45,road=dict(polygons=[dict(exterior=vertices,holes=[])]),
        route=dict(points=points,closed=False),start=dict(x_m=start['x'],y_m=start['y'],yaw_deg=start['angle']),
        background_color='#132b4a',road_color='#132b4a',features=features,
        mission=dict(kind='electromagnetic_gates',rule_snapshot='2026-12-10',switch_interval_s=[3,7],
            blackout_s=[.5,2.5],blackout_probability=.25,hold_probability=.25))
