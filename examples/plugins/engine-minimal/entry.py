"""Tiny bounded 1D engine, for assembly acceptance, not a vehicle simulator."""
import math
from gatecar_plugins.simulation_contracts import EngineDefinition


class Engine:
    def reset(self, config, scene):
        self.x = 0.
        self.boundary = scene.get('boundary_m', 1.)
        if type(self.boundary) not in (int, float) or not math.isfinite(self.boundary) or self.boundary <= 0:
            raise ValueError('boundary_m must be positive and finite')
        self.collision = False

    def sample(self, now_s):
        return {'position': {'value': self.x, 'sampled_at_s': now_s, 'unit': 'm'}}

    def advance(self, dt_s, command):
        speed = command.get('speed_m_s', 0.)
        if type(speed) not in (int, float) or not math.isfinite(speed) or abs(speed) > 10:
            raise ValueError('speed_m_s must be finite within [-10,10]')
        if self.collision:
            return
        target = self.x + speed*dt_s
        self.collision = abs(target) >= self.boundary
        self.x = max(-self.boundary, min(self.boundary, target))

    def snapshot(self):
        return {'x_m': self.x, 'collision': self.collision}

    def close(self):
        pass


def setup(ctx):
    ctx.provide('engine.minimal', EngineDefinition(Engine))
