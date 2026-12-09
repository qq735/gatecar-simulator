"""The packet fast path retains plugin isolation and ordinary copy semantics."""
from copy import deepcopy as standard_copy
import numpy as np

from gatecar_plugins._data_copy import deepcopy


def test_packet_copy_detaches_pixels_and_preserves_cycles_and_aliases():
    pixels = [7, 8, 9]
    original = dict(camera=pixels, alias=pixels)
    original['self'] = original
    copied = deepcopy(original)
    assert copied is not original and copied['self'] is copied
    assert copied['camera'] is copied['alias'] and copied['camera'] is not pixels
    copied['camera'][0] = 99
    assert pixels == [7, 8, 9]


def test_plugin_custom_copy_and_tuple_aliases_are_retained():
    class PluginValue:
        def __init__(self, payload): self.payload = payload
        def __deepcopy__(self, memo):
            result = PluginValue(standard_copy(self.payload, memo))
            memo[id(self)] = result
            result.custom = True
            return result
    payload = [1]
    original = dict(plugin=PluginValue(payload), payload=payload, tuple=(payload,))
    copied = deepcopy(original)
    assert copied['plugin'].custom
    assert copied['plugin'].payload is copied['payload'] is copied['tuple'][0]
    copied['payload'].append(2)
    assert payload == [1]


def test_array_and_container_subclass_fallbacks_keep_their_types():
    class PluginList(list):
        def __deepcopy__(self, memo):
            return PluginList(['custom', *standard_copy(list(self), memo)])
    original = dict(array=np.arange(3), scalar=np.int64(7), values=PluginList([1]))
    copied = deepcopy(original)
    assert type(copied['scalar']) is np.int64 and copied['scalar'] == 7
    assert type(copied['values']) is PluginList and copied['values'] == ['custom', 1]
    copied['array'][0] = 42
    assert original['array'][0] == 0


def test_explicit_memo_keeps_the_standard_sharing_policy():
    value = [1]
    shared = object()
    assert deepcopy(value, {id(value): shared}) is shared
    assert deepcopy(7, {id(7): shared}) is standard_copy(7, {id(7): shared})
