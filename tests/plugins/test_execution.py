import pytest

from gatecar_kernel import Kernel, Plugin, Service
from gatecar_plugins.execution import ExecutionChain, ExecutionError, ExecutionRejected, rewrite, reject, takeover


def test_rewrite_order_controller_and_final_validation_are_observable():
    chain = ExecutionChain()
    chain.register('first', 'input', lambda value, ctx: rewrite({'speed': value['speed']+1}), order=1)
    chain.register('second', 'input', lambda value, ctx: rewrite({'speed': value['speed']*2}), order=2)
    chain.register('limit', 'output', lambda value, ctx: rewrite({'speed': min(4, value['speed'])}))
    position = [0]
    def advance(command):
        position[0] += command['speed']*.005
        return position[0]
    def validate(command):
        if not 0 <= command['speed'] <= 4: raise ValueError('out of range')
        return command
    assert chain.cycle({'speed': 2}, lambda samples: samples, validate, advance) == .02
    assert [row['hook'] for row in chain.describe()['trace']] == ['first', 'second', 'limit']
    assert all(row['elapsed_s'] >= 0 for row in chain.describe()['trace'])


def test_rejection_never_calls_controller_or_advances():
    chain = ExecutionChain()
    chain.register('safety', 'input', lambda value, ctx: reject('disabled'))
    def forbidden(*args): raise AssertionError('must not run')
    with pytest.raises(ExecutionRejected, match='disabled'):
        chain.cycle({}, forbidden, forbidden, forbidden)
    assert chain.describe()['trace'][-1]['action'] == 'reject'


def test_controller_takeover_still_passes_output_and_final_constraints():
    chain = ExecutionChain()
    chain.register('override', 'controller', lambda value, ctx: takeover({'speed': 99}))
    def forbidden(*args): raise AssertionError('must not run')
    def validate(value):
        if value['speed'] > 4: raise ValueError('speed limit')
        return value
    with pytest.raises(ValueError, match='speed limit'):
        chain.cycle({}, forbidden, validate, forbidden)
    assert chain.describe()['trace'][-1]['action'] == 'takeover'
    chain.register('clamp', 'output', lambda value, ctx: rewrite({'speed': min(value['speed'], 4)}))
    # Engine constraint remains final even after output is rewritten.
    def collision(value): return {'position': min(value['speed'], 1), 'collision': value['speed'] >= 1}
    assert chain.cycle({}, forbidden, validate, collision) == {'position': 1, 'collision': True}


def test_takeover_cannot_replace_physics_or_non_controller_stages():
    chain = ExecutionChain()
    with pytest.raises(ValueError): chain.register('bad', 'advance', lambda value, ctx: takeover({}))
    chain.register('bad', 'output', lambda value, ctx: takeover({}))
    with pytest.raises(ExecutionError, match='Only controller'):
        chain.apply('output', {})


def test_throwing_or_async_hook_fails_closed_and_is_traced():
    chain = ExecutionChain()
    async def async_result(): return rewrite({})
    chain.register('async-result', 'input', lambda value, ctx: async_result())
    with pytest.raises(ExecutionError, match='synchronously'): chain.apply('input', {})
    assert chain.describe()['trace'][-1]['action'] == 'error'
    assert chain.describe()['trace'][-1]['hook'] == 'async-result'


def test_v2_disable_and_reload_replace_execution_behavior():
    kernel = Kernel()
    chain = ExecutionChain(kernel.root)
    def publish(delta):
        def setup(ctx):
            ctx.provide('execution.bias', dict(schema='gatecar.execution.hook.v1', stage='input', callback=lambda value, info: rewrite({'x': value['x']+delta})))
        kernel.root.register(Plugin('bias-plugin', setup, provides=(Service('execution.bias'),)))
        kernel.root.enable('bias-plugin')
    try:
        publish(2)
        assert chain.apply('input', {'x': 1}) == {'x': 3}
        kernel.root.disable('bias-plugin')
        assert chain.apply('input', {'x': 1}) == {'x': 1}
        publish(4)
        assert chain.apply('input', {'x': 1}) == {'x': 5}
    finally:
        chain.close()
        kernel.close()


def test_manual_hook_cleanup_is_bound_to_plugin_lifecycle():
    kernel = Kernel()
    chain = ExecutionChain()
    def setup(ctx):
        chain.register('owned', 'output', lambda value, info: rewrite({'x': 5}), cleanup=ctx.cleanup)
    kernel.root.register(Plugin('hook-plugin', setup))
    kernel.root.enable('hook-plugin')
    assert chain.apply('output', {}) == {'x': 5}
    kernel.root.disable('hook-plugin')
    assert chain.apply('output', {'x': 1}) == {'x': 1}
    chain.close()
    with pytest.raises(ExecutionError, match='closed'): chain.apply('input', {})
    kernel.close()


@pytest.mark.parametrize('other_stage_hook', [False, True])
def test_empty_stage_result_remains_isolated(other_stage_hook):
    chain = ExecutionChain()
    if other_stage_hook:
        def forbidden(*args): raise AssertionError('Different stage must not execute')
        chain.register('other', 'output', forbidden)
    original = {'channels': {'gyro': [1, 2]}}
    result = chain.apply('sensors', original)
    result['channels']['gyro'].append(3)
    assert original == {'channels': {'gyro': [1, 2]}}
    original['channels']['gyro'][0] = 9
    assert result['channels']['gyro'] == [1, 2, 3]
    chain.close()
    with pytest.raises(ExecutionError, match='closed'):
        chain.apply('sensors', original)


def test_empty_controller_stage_isolates_input_and_returned_command():
    chain = ExecutionChain()
    original = {'values': [1]}
    retained = []
    def controller(samples):
        samples['values'].append(2)
        retained.append(samples)
        return samples
    result = chain.apply('controller', original, default=controller)
    assert original == {'values': [1]}
    assert result == {'values': [1, 2]}
    retained[0]['values'].append(3)
    assert result == {'values': [1, 2]}
    result['values'].append(4)
    assert retained[0]['values'] == [1, 2, 3]


def test_empty_controller_stage_keeps_reentrancy_guard_and_recovers_after_error():
    chain = ExecutionChain()
    def reentrant(samples): return chain.apply('input', samples)
    with pytest.raises(ExecutionError):
        chain.apply('controller', {}, default=reentrant)
    async def asynchronous(samples): return samples
    with pytest.raises(ExecutionError, match='synchronously'):
        chain.apply('controller', {}, default=asynchronous)
    assert chain.apply('controller', {'speed': 1}, default=lambda samples: samples) == {'speed': 1}
