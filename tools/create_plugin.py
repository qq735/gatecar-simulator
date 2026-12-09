"""Generate a local plugin: python tools/create_plugin.py my-plugin /path/to/plugins."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gatecar_plugins.plugin_host import _ID_RE


def create(identifier,directory):
    if not _ID_RE.fullmatch(identifier):raise ValueError('id 应为 3–48 位小写字母、数字或短横线')
    target=Path(directory)/identifier
    target.mkdir(parents=True,exist_ok=False)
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
    args=parser.parse_args()
    print(create(args.id,args.directory))
