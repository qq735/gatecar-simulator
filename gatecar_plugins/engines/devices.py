"""Session-owned sensor sources, distinct from sensor.* packet processors."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import random

from gatecar_plugins.capabilities import compatibility
from gatecar_plugins.sensors import descriptor as processor_descriptor, parameters, sync


@dataclass(frozen=True)
class DeviceContext:
    parameters: dict
    engine: str
    seed: int
    rng: random.Random


class DeviceSources:
    def __init__(self):
        self.instances = []
        self.metadata = []

    def configure(self, scope, selections, capabilities, seed):
        if not isinstance(selections, list) or len(selections) > 32:
            raise ValueError('devices must be an array of at most 32 sources')
        try:
            offers = scope.services('sensor.device.')
            for choice in selections:
                if not isinstance(choice, dict) or set(choice)-{'service','parameters'}:
                    raise ValueError('Invalid device source selection')
                offer = offers.get(choice.get('service'))
                if offer is None or offer['version'] != '1.0.0':
                    raise ValueError('Missing or incompatible sensor device source')
                spec = offer['value']
                if not isinstance(spec, dict) or spec.get('schema') != 'gatecar.sensor.device.v1':
                    raise ValueError('Expected gatecar.sensor.device.v1')
                if set(spec)-{'schema','name','parameters','requires','create'}:
                    raise ValueError('Unknown sensor device fields')
                processor_descriptor(dict(schema='gatecar.sensor.processor.v1', name=spec.get('name'), sensor='gyro',
                                          parameters=spec.get('parameters', {}), requires=spec.get('requires', {}), create=spec.get('create')))
                errors = compatibility(spec.get('requires', {}), capabilities)
                if errors:
                    raise ValueError('; '.join(errors))
                params = parameters(spec, choice.get('parameters', {}))
                derived = int.from_bytes(hashlib.sha256(f"{seed}:{choice['service']}".encode()).digest()[:8], 'big')
                context = DeviceContext(deepcopy(params), capabilities['active_engine'], derived, random.Random(derived))
                instance = sync(spec['create'](context))
                self.instances.append(instance)
                if not callable(getattr(instance, 'sample', None)) or not callable(getattr(instance, 'close', None)):
                    raise ValueError('Device source requires sample(now_s, samples) and close()')
                self.metadata.append(dict(service=choice['service'], provider=offer['provider'],
                                          parameters=params, seed=str(derived)))
        except BaseException:
            self.close()
            raise

    def sample(self, now_s, samples):
        value = deepcopy(samples)
        for instance in self.instances:
            value = sync(instance.sample(now_s, deepcopy(value)))
            if not isinstance(value, dict):
                raise ValueError('Device sample must return a native input object')
            json.dumps(value, allow_nan=False)
        return value

    def close(self):
        failed = []
        errors = []
        for instance in reversed(self.instances):
            try:
                close = getattr(instance, 'close', None)
                if callable(close):
                    sync(close())
            except Exception as error:
                failed.append(instance)
                errors.append(str(error))
        self.instances = list(reversed(failed))
        if errors:
            raise RuntimeError('Sensor device cleanup incomplete: '+'; '.join(errors))
