"""Official replaceable HTML shell and independent ES-module panels."""
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP_ROOT = ROOT.parents[2]


def text_asset(path):
    return {'body': path.read_text(encoding='utf-8'), 'mime': 'text/javascript; charset=utf-8'}


def panel_assets(name):
    assets = {name+'.js': text_asset(ROOT/(name+'.js'))}
    if name == 'distribution':
        assets['update-ui.js'] = text_asset(APP_ROOT/'gatecar_plugins/web/update-ui.js')
    if name == 'view':
        native = APP_ROOT/'threewheel'
        source = (native/'view3d.js').read_text(encoding='utf-8').replace("from 'three'", "from './vendor/three.module.js'")
        for name, original in [('vehicle_threewheel.glb', './assets/vehicle_threewheel.glb'), ('camera_mount.glb', './assets/camera_mount.glb'), ('vehicle_legacy.glb', '/assets/vehicle_legacy.glb')]:
            source = source.replace(repr(original), "new URL('./assets/"+name+"', import.meta.url).href")
        assets['view3d.js'] = {'body': source, 'mime': 'text/javascript; charset=utf-8'}
        for name in ('three.module.js', 'three.core.js', 'OrbitControls.js', 'GLTFLoader.js', 'BufferGeometryUtils.js'):
            asset = text_asset(native/'vendor'/name)
            asset['body'] = asset['body'].replace("from 'three'", "from './three.module.js'")
            assets['vendor/'+name] = asset
        for name, source in [('vehicle_threewheel.glb', native/'assets/vehicle_threewheel.glb'), ('camera_mount.glb', native/'assets/camera_mount.glb'), ('vehicle_legacy.glb', APP_ROOT/'web/assets/vehicle.glb')]:
            assets['assets/'+name] = {'body': source.read_bytes(), 'mime': 'model/gltf-binary'}
    return assets


def setup(ctx):
    ctx.provide('ui.shell', {
        'schema': 'gatecar.ui.v1', 'kind': 'shell', 'title': 'GateCar',
        'html': (ROOT/'shell.html').read_text(encoding='utf-8')
    })
    contributions = [
        ('ui.page.workbench', 'workbench', 'page', '完整仿真工作台', -10),
        ('ui.panel.controls', 'controls', 'panel', '运行控制', 0),
        ('ui.panel.view3d', 'view', 'panel', '场地与车辆视图', 1),
        ('ui.panel.state', 'state', 'panel', '仿真状态', 2),
        ('ui.panel.replay', 'replay', 'panel', '运行回放', 3),
        ('ui.editor.controller', 'editor', 'editor', '控制器编辑器', 4),
        ('ui.panel.modules', 'modules', 'panel', '插件模块', 5),
        ('ui.menu.distribution', 'distribution', 'menu', '应用更新与分发设置', 6),
    ]
    for service, name, kind, title, order in contributions:
        ctx.provide(service, {
            'schema': 'gatecar.ui.v1', 'kind': kind, 'title': title,
            'slot': 'workbench' if name == 'workbench' else 'panels', 'order': order, 'entry': name+'.js',
            'assets': panel_assets(name)
        })
