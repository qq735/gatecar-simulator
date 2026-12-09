"""Metres, +x forward, +y left; gate/obstacle headings are radians."""


def setup(ctx):
    ctx.provide('scene.room', {
        'schema': 'gatecar.scene.v1',
        'name': '双车型门与障碍场地',
        'requires': {'engines': ['differential', 'front_steer'], 'capabilities': ['track', 'course']},
        'data': {
            'title': '双车型门与障碍场地', 'units': 'm', 'road_width_m': .6,
            'route': {'points': [[1,1],[4,1],[4,4],[1,4],[1,1]], 'closed': True},
            'room': {'vertices': [[0,0],[5,0],[5,5],[0,5]]},
            'start': {'x_m': 1.3, 'y_m': 1, 'yaw_deg': 0},
            'features': [
                {'kind': 'gate', 'id': 'gate-one', 'centre': [2.5,1],
                 'heading_rad': 0, 'width_m': .7, 'height_m': .5},
                {'kind': 'obstacle', 'id': 'cylinder-one', 'centre': [3,3], 'radius_m': .12},
                {'kind': 'zebra', 'id': 'zebra-one', 'centre': [3.3,1], 'heading_rad': 0}
            ]
        }
    })
