"""Generate a local plugin: python tools/create_plugin.py my-plugin /path/to/plugins."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gatecar_plugins.plugin_host import _ID_RE


def create(identifier,directory,api='v1',kind='service'):
    if api not in ('v1','v2'):raise ValueError('api 应为 v1 或 v2')
    kinds = ('service','scene','sensor','controller','engine','device','session','scheduler','ui','transport')
    if kind not in kinds or (kind!='service' and api!='v2'):
        raise ValueError('业务服务模板需要 --api v2')
    if not _ID_RE.fullmatch(identifier):raise ValueError('id 应为 3–48 位小写字母、数字或短横线')
    target=Path(directory)/identifier
    target.mkdir(parents=True,exist_ok=False)
    if api=='v2':
        service={'scene':'scene.','sensor':'sensor.','controller':'controller.','service':'demo.',
                 'engine':'engine.','device':'sensor.device.','ui':'ui.','transport':'transport.',
                 'session':'simulation.','scheduler':'simulation.'}[kind]+identifier
        service={'session':'simulation.session','scheduler':'simulation.scheduler','ui':'ui.shell','transport':'transport.http'}.get(kind,service)
        manifest=dict(schema='gatecar.plugin.v2',id=identifier,name=identifier,version='1.0.0',entry='entry.py',
                      requires={'kernel':'>=2.0.0'},provides=[dict(name=service,version='1.0.0')],inject=[])
        (target/'gatecar-plugin.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        (target/'entry.py').write_text('def setup(ctx):\n    ctx.provide('+repr(service)+', {"value": 0})\n    ctx.log("V2 service ready")\n',encoding='utf-8')
        if kind=='scene':
            source=(ROOT/'examples/plugins/scene-room/entry.py').read_text(encoding='utf-8')
            (target/'entry.py').write_text(source.replace("'scene.room'",repr(service)),encoding='utf-8')
        if kind=='sensor':
            source=(ROOT/'examples/plugins/gyro-noise/entry.py').read_text(encoding='utf-8')
            (target/'entry.py').write_text(source.replace("'sensor.gyro-noise'",repr(service)),encoding='utf-8')
        if kind=='controller':
            source=(ROOT/'examples/plugins/controller-shared/entry.py').read_text(encoding='utf-8')
            (target/'entry.py').write_text(source.replace("'controller.shared'",repr(service)),encoding='utf-8')
        if kind=='engine':
            source=(ROOT/'examples/plugins/engine-minimal/entry.py').read_text(encoding='utf-8')
            (target/'entry.py').write_text(source.replace("'engine.minimal'",repr(service)),encoding='utf-8')
        if kind=='device':
            source='''class Source:
    def __init__(self, context): pass
    def sample(self, now_s, inputs): return inputs
    def close(self): pass

def setup(ctx):
    ctx.provide(SERVICE, {'schema':'gatecar.sensor.device.v1','name':'Custom device','parameters':{},'requires':{},'create':Source})
'''.replace('SERVICE',repr(service))
            (target/'entry.py').write_text(source,encoding='utf-8')
        if kind in ('session','scheduler','transport'):
            if kind=='session':
                dependencies=['engine.minimal']
                source="from gatecar_plugins.session import Session\ndef setup(ctx):\n    value=Session(ctx.require('engine.minimal'))\n    ctx.cleanup(value.close)\n    value.reset()\n"
            elif kind=='scheduler':
                dependencies=['simulation.session']
                source="from gatecar_plugins.session import BatchScheduler\ndef setup(ctx):\n    value=BatchScheduler(ctx.require('simulation.session'))\n    ctx.cleanup(value.close)\n"
            else:
                dependencies=['application.commands','application.telemetry','simulation.session']
                source="from gatecar_plugins.transport import HTTPHost\ndef setup(ctx):\n    value=HTTPHost(ctx.require('application.commands'),ctx.require('application.telemetry'),ctx.require('simulation.session'))\n    ctx.cleanup(value.close)\n"
            source+='    ctx.provide('+repr(service)+', value)\n'
            manifest['inject']=[dict(name=n,version='>=1.0.0') for n in dependencies]
            (target/'entry.py').write_text(source,encoding='utf-8')
        if kind=='ui':
            source="def setup(ctx):\n    ctx.provide('ui.shell', {'schema':'gatecar.ui.v1','kind':'shell','title':'Custom shell','html':'<!doctype html><meta charset=utf-8><h1>Custom shell</h1>'})\n"
            (target/'entry.py').write_text(source,encoding='utf-8')
        (target/'gatecar-plugin.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return target
    manifest=dict(schema='gatecar.plugin.v1',id=identifier,name=identifier,version='1.0.0',entry='entry.py',
                  permissions=['command','panel','theme'],
                  requires=dict(host='>=1.2',engines=['differential','front_steer'],capabilities=['track']))
    (target/'gatecar-plugin.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (target/'entry.py').write_text('''def setup(host):
    host.log("插件已加载")
    host.command("status", "读取状态", lambda sim, args: sim.snapshot())
    host.panel("help", "说明", "panel.html")
    host.theme("night", "夜间", {"--bg": "#202432"})
''',encoding='utf-8')
    (target/'panel.html').write_text('<!doctype html><meta charset="utf-8"><h1>插件说明</h1><p>通过命令读取仿真状态。</p>',encoding='utf-8')
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('id');parser.add_argument('directory',type=Path)
    parser.add_argument('--api',choices=['v1','v2'],default='v1')
    parser.add_argument('--kind',choices=['service','scene','sensor','controller','engine','device','session','scheduler','ui','transport'],default='service')
    args=parser.parse_args()
    print(create(args.id,args.directory,args.api,args.kind))
