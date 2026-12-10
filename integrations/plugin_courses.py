"""Shared scene geometry and a narrow adapter to the original course contract."""
import math
import numpy as np
from shapely import contains_xy
from shapely.geometry import Point, box
from shapely.affinity import rotate, translate


def prepare_scene(data, *, gate_posts=False, name='plugin-track.json'):
    """Compile one canonical geometry for display, camera and both collision paths."""
    from track import Track
    from copy import deepcopy
    data = deepcopy(data)
    if not isinstance(data, dict) or 'route' not in data:
        raise ValueError('场地须包含 route')
    track = Track.from_data(data,name=name)
    if gate_posts:
        features = list(track.features)
        ids = {f.get('id') for f in features}
        for f in track.features:
            if f['kind'] != 'gate':continue
            angle = f.get('heading_rad',0)
            normal = np.array([-math.sin(angle),math.cos(angle)])
            for sign in (-1,1):
                identifier = f['id']+'-post-'+str(sign)
                if identifier in ids:raise ValueError('场地元素 id 与门柱保留名称冲突：'+identifier)
                features.append(dict(kind='obstacle',id=identifier,
                    centre=(np.asarray(f['centre'])+sign*(f['width_m']/2+.025)*normal).tolist(),
                    length_m=.05,width_m=.05,heading_rad=angle))
                ids.add(identifier)
        data = {**track.data,'features':features}
        track = Track.from_data(data,name=name)
    if not track.closed and track.data.get('environment')!='open_field':
        raise ValueError('插件场地当前需要闭合路线')
    if not math.isfinite(track.length) or track.length > 5000:
        raise ValueError('插件路线长度须不超过 5 km')
    counts = np.maximum(1, np.ceil(track.ds/.025)).astype(np.int64)
    if int(counts.sum()) > 200000:
        raise ValueError('插件路线过长，最多支持 5 km 的采样路线')
    points = []
    for a,b,count in zip(track.points, track.points[1:], counts):
        points.extend(np.linspace(a,b,int(count),endpoint=False).tolist())
    points.append(track.points[-1].tolist())
    return Track.from_data({**track.data,'route':dict(points=points,closed=track.closed)},name=name)


def scene_data(item):
    from gatecar_plugins.scenario_plugins import manifest
    item=manifest(item)
    if item['kind'] == 'track':
        track = item['track']
        return dict(units='m', title=item['name'], road_width_m=track['width_m'],
                    route=dict(points=track['points'], closed=True), features=[])
    if item['kind'] != 'map':
        raise ValueError('请选择地图或白道插件')
    layout = item['map']
    if layout.get('environment')=='open_field':
        from integrations.open_field import compile_field
        return compile_field(item)
    objects = {obj['id']: obj for obj in layout['objects']}
    start = next(obj for obj in objects.values() if obj['type'] == 'start')
    # V1 maps have no road geometry: their gate order defines a demo centreline.
    anchors = [[start['x'], start['y']]]
    features = []
    for uid in layout['gate_order']:
        gate = objects[uid]
        angle = math.radians(gate['angle'])
        direction = np.array([math.cos(angle), math.sin(angle)])
        centre = np.array([gate['x'], gate['y']])
        anchors.extend([(centre - .35*direction).tolist(), centre.tolist(), (centre + .35*direction).tolist()])
        features.append(dict(kind='gate', id=uid, label=uid, centre=centre.tolist(),
                             heading_rad=angle, width_m=gate['width'], height_m=gate['height'], length_m=.05))
        normal = np.array([-direction[1], direction[0]])
        for sign in (-1, 1):
            features.append(dict(kind='obstacle', id=f'{uid}-post-{sign}',
                                 centre=(centre + sign*(gate['width']/2+.025)*normal).tolist(),
                                 length_m=.05, width_m=.05, heading_rad=angle, collision_only=True))
    anchors.append(anchors[0])
    points = []
    for a, b in zip(anchors, anchors[1:]):
        points.extend(np.linspace(a, b, max(2, math.ceil(math.dist(a,b)/.025)), endpoint=False).tolist())
    points.append(anchors[0])
    for obj in objects.values():
        if obj['type'] == 'cylinder':
            features.append(dict(kind='obstacle', id=obj['id'], centre=[obj['x'],obj['y']],
                                 radius_m=obj['radius'], height_m=obj['height'],length_m=2*obj['radius'], width_m=2*obj['radius']))
        elif obj['type'] in ('grid', 'bump'):
            features.append(dict(kind=obj['type'], id=obj['id'], centre=[obj['x'],obj['y']],
                                 heading_rad=math.radians(obj.get('angle',0)), **{k:v for k,v in obj.items() if k in ('height','radius','pitch','width','length')}))
    return dict(units='m', title=item['name'], route=dict(points=points, closed=True), road_width_m=.45,
                room=dict(vertices=[[0,0],[layout['width'],0],[layout['width'],layout['height']],[0,layout['height']]]),
                start=dict(x_m=start['x'],y_m=start['y'],yaw_deg=start['angle']), features=features)


def obstacle_shapes(track):
    result = []
    for feature in track.features:
        if feature.get('kind') not in ('brick','obstacle'):
            continue
        x,y = feature['centre']
        if 'radius_m' in feature:
            shape = Point(x,y).buffer(feature['radius_m'])
        else:
            shape = box(-feature.get('length_m',.24)/2,-feature.get('width_m',.115)/2,
                        feature.get('length_m',.24)/2,feature.get('width_m',.115)/2)
            shape = translate(rotate(shape,feature.get('heading_rad',0),use_radians=True),x,y)
        result.append(shape)
    return result


class TrackCourse:
    def __init__(self, track):
        from course import Course
        self.track = track
        self.open_field=track.data.get('environment')=='open_field'
        self.kind = 'plugin'
        self.points,self.ds,self.s,self.length,self.tree = track.points,track.ds,track.s,track.length,track.tree
        self.tags = ['直道'] * len(self.points)
        self.start = (track.start['x_m'],track.start['y_m'],math.radians(track.start['yaw_deg']))
        self.gates = []
        for f in track.features:
            if f.get('kind') == 'gate':
                _,i = track.tree.query(f['centre'])
                self.gates.append(dict(id=f['id'],name=f.get('label',f['id']),centre=f['centre'],
                                       heading=f.get('heading_rad',0),progress=float(track.s[i]),
                                       width=f['width_m'],height=f.get('height_m',.5)))
        self.gate = self.gates[0] if self.gates else dict(centre=[1e6,1e6],heading=0)
        self.visible_shape = track.road
        self.room = track.room_vertices
        self.features = []
        self._locate = Course.locate

    def locate(self,xy,progress=None):
        if self.open_field:
            distance,index=self.tree.query(xy)
            return float(self.s[index]),float(distance),int(index)
        return self._locate(self,xy,progress)

    def pose(self,progress):return self.track.pose(progress)
    def target(self,progress,lookahead=.4):return self.track.pose(progress+lookahead)[0]
    def element(self,progress,index):return '直道',0
    def height(self,xy):
        p=np.asarray(xy);height=np.zeros(p.shape[:-1])
        for feature in self.track.features:
            if feature['kind']=='bump':
                r=np.linalg.norm(p-np.asarray(feature['centre']),axis=-1)/feature['radius_m']
                height=np.maximum(height,feature['height_m']*np.sqrt(np.maximum(0,1-r*r)))
        return height
    def is_road(self,xy,width,gap):
        p = np.asarray(xy)
        return self.track.surface(p[...,0],p[...,1]) > 128
