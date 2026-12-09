SOURCE = '''def reset(config):
    return {'engine': config['engine'], **config['plugin_parameters']}

def step(sensors, state):
    pixels = sensors.get('camera_gray') or []
    width = 188 if len(pixels) == 22560 else 80
    height = len(pixels) // width
    white = []
    for y in range(height - 1, -1, -1):
        row = pixels[y * width:(y + 1) * width]
        white = [i for i, value in enumerate(row) if value > 128]
        if len(white) >= 3: break
    valid = len(white) >= 3
    error = (width / 2 - sum(white) / len(white)) / (width / 2) if valid else 0
    speed = state['speed_m_s'] if valid else 0
    correction = max(-1, min(1, error * state['gain']))
    if state['engine'] == 'differential':
        return {'left_speed_m_s': speed * (1 - correction), 'right_speed_m_s': speed * (1 + correction), 'enabled': valid}
    return {'speed_m_s': speed, 'steer_deg': correction * 25, 'enabled': valid}
'''


def setup(ctx):
    ctx.provide('controller.shared', {
        'schema': 'gatecar.controller.v1', 'name': '双车型基础循线算法', 'language': 'python',
        'requires': {'engines': ['differential', 'front_steer']},
        'parameters': {
            'speed_m_s': {'type': 'number', 'min': 0, 'max': 1, 'default': .3},
            'gain': {'type': 'number', 'min': 0, 'max': 5, 'default': 1}
        }, 'source': SOURCE
    })
