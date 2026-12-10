"""Continuous planar collision checks for the displayed three-wheel vehicle.

Poses are rear-axle midpoint (x metres, y metres, yaw radians). The two plate
silhouettes come from the shipped CAD mesh. Wheel rectangles use the displayed
64x27 mm rear tyres and 58x28 mm front omniwheel dimensions. This is planar
geometric stopping, not contact dynamics or a height-aware rigid-body solver.
"""
from functools import lru_cache
from pathlib import Path
import json
import math
import struct
import sys

import numpy as np
from shapely import polygons, union_all
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points

ROOT = Path(sys._MEIPASS)/'threewheel' if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
CONTACT_TOLERANCE_M = 1e-6
AREA_TOLERANCE_M2 = 1e-14


def integrate_pose(pose, left, right, track_width, dt):
    """Exact constant-wheel-speed differential arc, including on-spot turns."""
    x, y, yaw = map(float, pose)
    speed = (left + right) / 2
    omega = (right - left) / track_width
    if abs(omega) < 1e-10:
        return (x + speed * math.cos(yaw) * dt,
                y + speed * math.sin(yaw) * dt, yaw)
    heading = yaw + omega * dt
    return (x + speed / omega * (math.sin(heading) - math.sin(yaw)),
            y - speed / omega * (math.cos(heading) - math.cos(yaw)), heading)


def _solid_exteriors(shape):
    # Plate holes are covered by the installed fan/axle assemblies. Preserve
    # outer concavities; the vehicle is deliberately NOT one convex hull.
    if shape.geom_type == 'Polygon':
        return Polygon(shape.exterior)
    return union_all([Polygon(part.exterior) for part in shape.geoms
                      if part.geom_type == 'Polygon'])


@lru_cache(maxsize=1)
def _cad_plate_shape():
    """Project plate triangles from this package's GLB, never execute its data."""
    path = ROOT / 'assets' / 'vehicle_threewheel.glb'
    if not path.is_file():
        # Same metre-coordinate outlines used by view3d.js's explicit fallback.
        lower = Polygon([(-.012, -.062), (.043, -.062), (.043, -.08), (.119, -.08),
                         (.119, .08), (.043, .08), (.043, .062), (-.012, .062)])
        upper = Polygon([(.032, -.04), (.041, -.075), (.115, -.075), (.119, -.04),
                         (.179, -.04), (.17, 0), (.179, .04), (.119, .04),
                         (.115, .075), (.041, .075), (.032, .04)])
        return union_all([lower, upper]), 'display-fallback-contours'
    raw = path.read_bytes()
    magic, version, total = struct.unpack_from('<III', raw)
    if magic != 0x46546C67 or version != 2 or total != len(raw):
        raise ValueError('车模 GLB 文件无效。')
    length, kind = struct.unpack_from('<II', raw, 12)
    if kind != 0x4E4F534A:
        raise ValueError('车模缺少 GLB JSON。')
    model = json.loads(raw[20:20 + length])
    binary_offset = 20 + length + 8
    if struct.unpack_from('<I', raw, 20 + length + 4)[0] != 0x004E4942:
        raise ValueError('车模缺少 GLB 二进制坐标。')

    def accessor(index):
        item = model['accessors'][index]
        view = model['bufferViews'][item['bufferView']]
        dtype = {5121: 'u1', 5123: '<u2', 5125: '<u4', 5126: '<f4'}[item['componentType']]
        columns = {'SCALAR': 1, 'VEC3': 3}[item['type']]
        offset = binary_offset + view.get('byteOffset', 0) + item.get('byteOffset', 0)
        stride = view.get('byteStride', np.dtype(dtype).itemsize * columns)
        return np.ndarray((item['count'], columns), dtype=dtype, buffer=raw,
                          offset=offset, strides=(stride, np.dtype(dtype).itemsize))

    plates = []
    for node in model.get('nodes', []):
        if 'mesh' not in node or not node.get('name', '').startswith(('A01_', 'A02_')):
            continue
        if any(name in node for name in ('matrix', 'translation', 'rotation', 'scale')):
            raise ValueError('车板模型变换已变化，请重新核对碰撞轮廓。')
        for primitive in model['meshes'][node['mesh']]['primitives']:
            if primitive.get('mode', 4) != 4:
                continue
            vertices = accessor(primitive['attributes']['POSITION'])[:, [0, 2]].astype(float)
            vertices[:, 1] *= -1  # GLB world z is negative map y.
            if 'indices' in primitive:
                triangles = vertices[accessor(primitive['indices']).reshape(-1, 3)]
            else:
                triangles = vertices.reshape(-1, 3, 2)
            a, b = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
            area2 = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
            projected = union_all(polygons(triangles[area2 > 1e-14]))
            plates.append(_solid_exteriors(projected))
    if len(plates) != 2:
        raise ValueError('车模中未找到两层车板轮廓。')
    return union_all(plates), 'vehicle_threewheel.glb:A01/A02-planar-silhouettes'


def _dimensions(config):
    values = tuple(float(config.get(key, default)) for key, default in (
        ('wheelbase_m', .137), ('track_width_m', .155),
        ('rear_wheel_diameter_m', .064), ('front_wheel_diameter_m', .058)))
    if not all(math.isfinite(value) and value > 0 for value in values):
        raise ValueError('车身及轮子尺寸必须为有限正数。')
    return values


@lru_cache(maxsize=24)
def _local_geometry(wheelbase, track_width, rear_diameter, front_diameter):
    chassis, source = _cad_plate_shape()
    # Rear wheel centres are +/- track/2. Tyre width=.027; front hub width=.028.
    parts = (
        ('rear_left_wheel', box(-rear_diameter / 2, track_width / 2 - .0135,
                                rear_diameter / 2, track_width / 2 + .0135)),
        ('rear_right_wheel', box(-rear_diameter / 2, -track_width / 2 - .0135,
                                 rear_diameter / 2, -track_width / 2 + .0135)),
        ('front_wheel', box(wheelbase - front_diameter / 2, -.014,
                            wheelbase + front_diameter / 2, .014)),
        ('chassis', chassis),
    )
    footprint = union_all([shape for _, shape in parts])
    all_coordinates = [xy for _, shape in parts for poly in
                       ([shape] if shape.geom_type == 'Polygon' else shape.geoms)
                       for xy in poly.exterior.coords]
    radius = max(math.hypot(x, y) for x, y in all_coordinates)
    return footprint, parts, radius, source


def _transform(shape, pose):
    x, y, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    return affine_transform(shape, [c, -s, s, c, x, y])


def body_shape(pose, config):
    """Full non-convex footprint (Shapely Polygon/MultiPolygon), in metres."""
    return _transform(_local_geometry(*_dimensions(config))[0], pose)


def footprint_info(config):
    footprint, _, radius, source = _local_geometry(*_dimensions(config))
    return dict(source=source, local_bounds_m=list(footprint.bounds), radius_m=radius,
                rear_tyre_width_m=.027, front_hub_width_m=.028,
                contact_tolerance_m=CONTACT_TOLERANCE_M,
                scope='车板实际平面外轮廓及轮胎包络；不模拟高度穿越或撞击动力学。')


class CollisionWorld:
    """Static brick polygons and the complete, possibly concave room boundary."""
    def __init__(self, room_polygon, features, *, solid_boundary=True):
        self.solid_boundary=solid_boundary
        self.room = room_polygon
        if self.room.is_empty or not self.room.is_valid or self.room.geom_type != 'Polygon':
            raise ValueError('房间碰撞边界必须是有效多边形。')
        self.bricks = []
        for index, feature in enumerate(features):
            if feature.get('kind') not in ('brick', 'obstacle'):
                continue
            centre = tuple(map(float, feature['centre']))
            x, y = centre
            heading = float(feature.get('heading_rad', 0))
            length = float(feature.get('length_m', .24))
            width = float(feature.get('width_m', .115))
            if not all(math.isfinite(v) for v in (*centre, heading, length, width)) or min(length, width) <= 0:
                raise ValueError('砖障尺寸和位置无效。')
            shape = _transform(box(-length / 2, -width / 2, length / 2, width / 2),
                               (x, y, heading))
            if 'radius_m' in feature:
                radius=float(feature['radius_m'])
                if not math.isfinite(radius) or radius<=0:raise ValueError('圆柱半径无效')
                shape=Point(x,y).buffer(radius)
            self.bricks.append((str(feature.get('id', f'brick-{index}')), centre,
                                math.hypot(length, width) / 2, shape))
        self.walls = []
        for ring_index, ring in enumerate((self.room.exterior, *self.room.interiors)):
            coords = list(ring.coords)
            for index, (a, b) in enumerate(zip(coords, coords[1:])):
                ident = f'wall-{index}' if ring_index == 0 else f'wall-hole-{ring_index}-{index}'
                self.walls.append((ident, LineString([a, b])))

    def brick_contacts(self, pose, config):
        shape = body_shape(pose, config)
        return [ident for ident, _, _, brick in self.bricks
                if shape.intersection(brick).area > AREA_TOLERANCE_M2]

    def _assess(self, pose, local, candidates, check_walls):
        shape = _transform(local, pose)
        result = []
        minimum_brick = float('inf')
        if check_walls:
            inside = self.room.covers(shape)
            distance = float(shape.distance(self.room.boundary)) if inside else 0.
            penetrating = not inside and shape.difference(self.room).area > AREA_TOLERANCE_M2
            result.append((distance, penetrating, 'wall', None, self.room.boundary))
        for ident, _, _, brick in candidates:
            distance = float(shape.distance(brick))
            minimum_brick = min(minimum_brick, distance)
            penetrating = distance == 0 and shape.intersection(brick).area > AREA_TOLERANCE_M2
            result.append((distance, penetrating, 'brick', ident, brick))
        result.sort(key=lambda item: item[0])
        return shape, result, minimum_brick

    def _event(self, pose, config, item, time_s, fraction):
        distance, penetrating, kind, ident, obstacle = item
        local, parts, _, _ = _local_geometry(*_dimensions(config))
        shape = _transform(local, pose)
        on_car, on_obstacle = nearest_points(shape, obstacle)
        if kind == 'wall':
            ident, _ = min(self.walls, key=lambda wall: wall[1].distance(on_obstacle))
        part = min(parts, key=lambda pair: _transform(pair[1], pose).distance(on_obstacle))[0]
        point = [float(on_obstacle.x), float(on_obstacle.y)]
        return dict(kind=kind, id=ident, point=point, part=part,
                    contact_time_s=float(time_s), fraction=float(fraction),
                    safe_pose=list(map(float, pose)), initial_overlap=bool(penetrating),
                    clearance_m=float(distance), tolerance_m=CONTACT_TOLERANCE_M)

    def sweep(self, start_pose, left_m_s, right_m_s, track_width_m, dt, config):
        """Return the last guaranteed-clear pose before the earliest contact.

        Conservative advancement uses the distance to *all* nearby solids and
        the bound |v|+|omega|*radius on every vehicle point's velocity. Thus a
        thin obstacle cannot be skipped even when both end poses are clear.
        Contact time/point are within the explicit 1 micrometre distance
        tolerance, rather than a claim of exact impact dynamics.
        """
        start = tuple(map(float, start_pose))
        left, right, track_width, duration = map(float, (left_m_s, right_m_s, track_width_m, dt))
        if (len(start) != 3 or not all(math.isfinite(v) for v in (*start, left, right, track_width, duration))
                or track_width <= 0 or duration < 0):
            raise ValueError('碰撞扫掠参数无效。')
        local, _, radius, _ = _local_geometry(*_dimensions(config))
        speed = (left + right) / 2
        omega = (right - left) / track_width
        velocity_bound = abs(speed) + abs(omega) * radius
        centre_travel = abs(speed) * duration
        origin = Point(start[:2])
        # This inscribed-circle proof also works for concave room polygons:
        # no point can reach any boundary within this motion's radius bound.
        check_walls = self.solid_boundary and (not self.room.covers(origin)
                       or origin.distance(self.room.boundary) <= radius + centre_travel + CONTACT_TOLERANCE_M)
        candidates = [brick for brick in self.bricks
                      if math.dist(start[:2], brick[1]) <= radius + brick[2] + centre_travel + .20]
        end = integrate_pose(start, left, right, track_width, duration)
        if not check_walls and not candidates:
            return dict(pose=end, fraction=1., collision=None, minimum_brick_clearance_m=None)
        time_s = 0.
        pose = start
        minimum_brick = float('inf')

        def assess(at_pose):
            nonlocal minimum_brick
            shape, distances, brick_gap = self._assess(at_pose, local, candidates, check_walls)
            minimum_brick = min(minimum_brick, brick_gap)
            return distances

        items = assess(pose)
        if not items:
            return dict(pose=end, fraction=1., collision=None, minimum_brick_clearance_m=None)
        iterations = 0
        while True:
            nearest = items[0]
            distance, penetrating = nearest[:2]
            if penetrating:
                event = self._event(pose, config, nearest, time_s, time_s / duration if duration else 0.)
                break
            if distance <= CONTACT_TOLERANCE_M:
                # A previously stopped, merely touching vehicle may reverse
                # away. Probe no further than 8 micrometres of edge travel;
                # both midpoint and end must clear every touched obstacle.
                probe_dt = min(duration - time_s,
                               8 * CONTACT_TOLERANCE_M / max(velocity_bound, 1e-30))
                if probe_dt > 0 and time_s == 0 and velocity_bound > 0:
                    mid = integrate_pose(start, left, right, track_width, probe_dt / 2)
                    probe = integrate_pose(start, left, right, track_width, probe_dt)
                    mid_items, probe_items = assess(mid), assess(probe)
                    if (all(not item[1] for item in mid_items + probe_items)
                            and probe_items[0][0] > distance + CONTACT_TOLERANCE_M
                            and mid_items[0][0] > distance):
                        time_s, pose, items = probe_dt, probe, probe_items
                        continue
                event = self._event(pose, config, nearest, time_s, time_s / duration if duration else 0.)
                break
            remaining = duration - time_s
            if remaining <= 0 or velocity_bound == 0:
                return dict(pose=end, fraction=1., collision=None,
                            minimum_brick_clearance_m=minimum_brick if math.isfinite(minimum_brick) else None)
            if distance > velocity_bound * remaining + CONTACT_TOLERANCE_M:
                assess(end)
                return dict(pose=end, fraction=1., collision=None,
                            minimum_brick_clearance_m=minimum_brick if math.isfinite(minimum_brick) else None)
            advance = min(remaining, .9 * distance / velocity_bound)
            time_s += advance
            pose = integrate_pose(start, left, right, track_width, time_s)
            items = assess(pose)
            iterations += 1
            if iterations >= 10000:
                # Never commit the unchecked remainder. This guard is only
                # relevant to adversarial multi-second, grazing API motions.
                event = self._event(pose, config, items[0], time_s, time_s / duration if duration else 0.)
                event['resolution_limit'] = True
                break
        return dict(pose=pose, fraction=float(time_s / duration) if duration else 0., collision=event,
                    minimum_brick_clearance_m=minimum_brick if math.isfinite(minimum_brick) else None)
