from collections import deque


class CameraDelay:
    def __init__(self, context):
        self.delay=context.parameters['delay_ms']/1000
        self.dropout=context.parameters['dropout']
        self.rng=context.rng
        self.queue=deque()

    def process(self, packet, now_s):
        if packet is not None and self.rng.random()>=self.dropout:
            self.queue.append((now_s+self.delay,packet))
        if self.queue and self.queue[0][0]<=now_s+1e-8:
            return self.queue.popleft()[1]
        return None

    def close(self):
        self.queue.clear()


def setup(ctx):
    ctx.provide('sensor.camera-delay', {
        'schema': 'gatecar.sensor.processor.v1', 'name': '相机延迟与丢帧', 'sensor': 'camera',
        'parameters': {
            'delay_ms': {'type': 'number', 'min': 0, 'max': 1000, 'default': 40},
            'dropout': {'type': 'number', 'min': 0, 'max': 1, 'default': 0}
        }, 'create': CameraDelay
    })
