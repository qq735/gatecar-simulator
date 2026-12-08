"""示例插件：注册控制器、统计 tick、透明覆盖一个真实属性。"""
import native_core

_original_find_compiler = native_core.find_compiler


class DemoController:
    ticks = 0

    @staticmethod
    def control(state):
        return 0.0, 0.0


def _on_tick(*args, **kwargs):
    DemoController.ticks += 1


def _delegating_find_compiler():
    return _original_find_compiler()


def setup(host):
    host.provide('controller', DemoController)
    host.on('tick', _on_tick)
    host.override('native_core.find_compiler', _delegating_find_compiler)
    host.log('demo-controller 已启用')


def teardown(host):
    host.log('demo-controller 已停用')
