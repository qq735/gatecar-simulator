import importlib.util
from pathlib import Path


def setup(host):
    spec = importlib.util.spec_from_file_location('gatecar_demo_transport', Path(host.root) / 'transport.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    transport = module.Transport()
    host.cleanup(transport.close)

    def communicate(sim, args):
        if not isinstance(args, dict):
            raise ValueError('请输入连接参数')
        return transport.action(args)

    def compile_core(sim, args):
        sim.core.rebuild()
        sim.reset(sim.cfg)
        return {'core': sim.core.manifest}

    host.command('communicate', '实车通信', communicate)
    host.command('compile', '编译内置 C 核心', compile_core)
    host.command('debug', '控制器调试信息', lambda sim, args: {
        'output': sim.output, 'controller_error': sim.controller_error, 'core': sim.core.manifest})
    host.panel('connection', '串口与 TCP 调试', 'panel.html')
