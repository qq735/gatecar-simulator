class GyroNoise:
    def __init__(self, context):
        self.bias=context.parameters['bias_deg_s']
        self.std=context.parameters['std_deg_s']
        self.rng=context.rng

    def process(self, packet, now_s):
        if packet is not None:
            packet['value']+=self.bias+self.rng.gauss(0,self.std)
        return packet


def setup(ctx):
    ctx.provide('sensor.gyro-noise', {
        'schema': 'gatecar.sensor.processor.v1', 'name': '陀螺仪偏置与噪声', 'sensor': 'gyro',
        'parameters': {
            'bias_deg_s': {'type': 'number', 'min': -100, 'max': 100, 'default': 1},
            'std_deg_s': {'type': 'number', 'min': 0, 'max': 100, 'default': .5}
        }, 'create': GyroNoise
    })
