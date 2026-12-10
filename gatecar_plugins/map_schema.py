"""Existing v1 scene validation; independent of either app engine."""

from itertools import combinations

from math import radians, cos, sin, hypot

import re

from shapely.geometry import Polygon

BODY_RADIUS = .13

POST_RADIUS = .025

GATE_FRAME_HALF_DEPTH = .025

RULE_CLEARANCE = .50

SPECS = {
    'start': {'angle': (-360, 360)},
    'gate': {'angle': (-360, 360), 'width': (.35, 1.5), 'height': (.2, 1)},
    'grid': {'angle': (-360, 360), 'width': (.1, 3), 'length': (.1, 3), 'pitch': (.004, .010)},
    'bump': {'radius': (.125, .125), 'height': (.015, .015)},
    'cylinder': {'radius': (.10, .10), 'height': (.20, .20)},
}

def number(data, key, low, high):
    value = data.get(key)
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f'{key} 需为 {low:g}–{high:g} 范围内的数值')
    return value

def gate_footprint(item):
    """Top-view footprint including the modeled 50 mm-deep post feet."""
    heading = radians(item['angle'])
    x, y = item['x'], item['y']
    vx, vy = cos(heading), sin(heading)
    half_width = item['width'] / 2 + 2*POST_RADIUS
    return Polygon([
        (x + local_x*vx - local_y*vy, y + local_x*vy + local_y*vx)
        for local_x, local_y in [
            (-GATE_FRAME_HALF_DEPTH, -half_width), (GATE_FRAME_HALF_DEPTH, -half_width),
            (GATE_FRAME_HALF_DEPTH, half_width), (-GATE_FRAME_HALF_DEPTH, half_width),
        ]
    ])

def validate_map(data):
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('请选择版本 1 的场地图 JSON')
    width, height = (number(data, key, 2, 4) for key in ('width', 'height'))
    name = data.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ValueError('场地名称需为 1–60 字')
    objects = data.get('objects')
    if not isinstance(objects, list) or not 2 <= len(objects) <= 32:
        raise ValueError('场地需含 2–32 个元素')
    normalized = {}
    for obj in objects:
        if not isinstance(obj, dict):
            raise ValueError('无效场地元素')
        kind, uid = obj.get('type'), obj.get('id')
        if not isinstance(uid, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,40}', uid) or uid in normalized:
            raise ValueError('元素编号无效或重复')
        if not isinstance(kind, str) or kind not in SPECS:
            raise ValueError('未知场地元素类型')
        item = dict(id=uid, type=kind, x=number(obj, 'x', 0, width), y=number(obj, 'y', 0, height))
        if kind == 'cylinder':
            obj = {**obj, 'radius': .10, 'height': .20}
        item.update({key: number(obj, key, *limits) for key, limits in SPECS[kind].items()})
        angle = radians(item.get('angle', 0))
        x, y = item['x'], item['y']
        if kind == 'grid':
            dx = (abs(cos(angle)) * item['length'] + abs(sin(angle)) * item['width']) / 2
            dy = (abs(sin(angle)) * item['length'] + abs(cos(angle)) * item['width']) / 2
        elif kind == 'gate':
            dx = abs(sin(angle)) * (item['width'] / 2 + 2*POST_RADIUS) + abs(cos(angle)) * GATE_FRAME_HALF_DEPTH + RULE_CLEARANCE
            dy = abs(cos(angle)) * (item['width'] / 2 + 2*POST_RADIUS) + abs(sin(angle)) * GATE_FRAME_HALF_DEPTH + RULE_CLEARANCE
        else:
            dx = dy = item.get('radius', BODY_RADIUS)
        if x < dx - 1e-9 or x + dx > width + 1e-9 or y < dy - 1e-9 or y + dy > height + 1e-9:
            detail = '门体外缘到场边需至少 50 cm' if kind == 'gate' else '超出场地边界'
            raise ValueError(f'{uid}：{detail}')
        normalized[uid] = item
    if sum(item['type'] == 'start' for item in normalized.values()) != 1:
        raise ValueError('需要且仅能设置一个发车点')
    gates = {uid for uid, item in normalized.items() if item['type'] == 'gate'}
    ordered_gates = [item for item in normalized.values() if item['type'] == 'gate']
    gate_shapes = [(obj['id'], gate_footprint(obj)) for obj in ordered_gates]
    for (left_id, left), (right_id, right) in combinations(gate_shapes, 2):
        if left.intersects(right):
            raise ValueError(f'{left_id} 与 {right_id} 的门体占地重叠，请移动或旋转一扇门')
    cylinders = [obj for obj in normalized.values() if obj['type'] == 'cylinder']
    for a, b in combinations(cylinders, 2):
        if hypot(a['x']-b['x'], a['y']-b['y']) < a['radius'] + b['radius'] - 1e-9:
            raise ValueError(f"{a['id']} 与 {b['id']} 的圆柱重叠")
    for obj in cylinders:
        for gate in ordered_gates:
            distance = hypot(obj['x']-gate['x'], obj['y']-gate['y']) - obj['radius']
            if distance < RULE_CLEARANCE - 1e-9:
                raise ValueError(f"{obj['id']} 离 {gate['id']} 中心仅 {distance*100:.1f} cm（量到圆柱外缘），需至少 50 cm")
    order = data.get('gate_order')
    if not isinstance(order, list) or not 1 <= len(order) <= 8 or any(not isinstance(uid, str) for uid in order) or len(order) != len(gates) or set(order) != gates:
        raise ValueError('请设置 1–8 扇门，穿门顺序须包含每扇门一次')
    result=dict(version=1, name=name.strip(), width=width, height=height, objects=list(normalized.values()), gate_order=order)
    if 'environment' in data:
        if data['environment']!='open_field':raise ValueError('无效的开放场地环境')
        result['environment']='open_field'
    return result
