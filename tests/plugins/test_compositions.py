"""Acceptance of real configuration compositions and browser controls."""
import http.client
import json
import os
from pathlib import Path
import socket
from urllib.parse import urlsplit

import pytest

from gatecar_kernel import Plugin, Service
from gatecar_plugins.assembly import Application, load
from gatecar_plugins.transport import RouteUnavailable


ROOT = Path(__file__).resolve().parents[2]


def config(name, tmp_path):
    value = json.loads((ROOT/'examples'/name).read_text(encoding='utf-8'))
    parameters = value.setdefault('parameters', {})
    parameters.setdefault('storage.file', {})['root'] = str(tmp_path/'documents')
    parameters.setdefault('distribution.local', {})['root'] = str(tmp_path/'installed')
    parameters.setdefault('legacy.host', {})['root'] = str(tmp_path/'installed')
    parameters.setdefault('updates.github', {})['root'] = str(tmp_path/'updates')
    parameters.setdefault('storage.replays', {})['root'] = str(tmp_path/'replays')
    return value


def request(endpoint, path, value=None):
    url = urlsplit(endpoint)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    try:
        body = None if value is None else json.dumps(value)
        connection.request('GET' if value is None else 'POST', path, body=body,
                           headers={'Content-Type': 'application/json'})
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw) if response.getheader('Content-Type', '').startswith('application/json') else raw
    finally:
        connection.close()


def test_numeric_loopback_host_starts_without_reverse_dns(tmp_path, monkeypatch):
    def reject_lookup(*args):
        raise AssertionError('Numeric loopback startup must not depend on DNS')
    monkeypatch.setattr(socket, 'getfqdn', reject_lookup)
    with Application(config('browser.json', tmp_path), ROOT/'examples') as app:
        host = app.kernel.root.get('transport.http')
        assert host.server.server_name == '127.0.0.1'
        assert request(host.endpoint, '/api/state')[0] == 200


@pytest.mark.parametrize('name', ['headless-minimal.json', 'headless-differential.json', 'headless-steering.json'])
def test_official_headless_compositions_run_same_entrypoint(name):
    with load(ROOT/'examples'/name) as app:
        result = app.run()
        assert result['tick'] == 20
        assert result['time_s'] == .1
        assert result['state'] == 'paused'
        assert result['error'] == ''
        assert result['engine'] is not None


@pytest.mark.parametrize('name', ['browser.json', 'desktop.json'])
def test_host_compositions_release_routes_port_and_thread(name, tmp_path):
    app = Application(config(name, tmp_path), ROOT/'examples')
    host = app.kernel.root.get('transport.http')
    port = urlsplit(host.endpoint).port
    try:
        assert request(host.endpoint, '/api/state')[0] == 200
        assert b'GateCar' in request(host.endpoint, '/')[1]
        assert 'simulation.session' in app.kernel.root.services()
        if name == 'desktop.json':
            desktop = app.kernel.root.get('host.desktop')
            assert desktop.transport is host
            assert desktop.window is None
        app.kernel.root.disable('transport.http')
        assert not host.thread.is_alive()
        with pytest.raises(RouteUnavailable): host.routes.dispatch('GET', '/api/state', {})
        with socket.socket() as probe:
            # Match HTTPServer's POSIX reuse policy so closed connections in
            # TIME_WAIT do not masquerade as a surviving listener.
            if os.name != 'nt':
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(('127.0.0.1', port))
        with pytest.raises(OSError):
            request(host.endpoint, '/api/state')
    finally:
        app.close()


def test_ui_stale_generation_rejected_and_shell_replaced_over_real_http(tmp_path):
    with Application(config('browser.json', tmp_path), ROOT/'examples') as app:
        host = app.kernel.root.get('transport.http')
        status, catalog = request(host.endpoint, '/api/ui')
        assert status == 200
        row = next(item for item in catalog['contributions'] if item['service'] == 'ui.panel.controls')
        assert request(host.endpoint, row['descriptor']['entry'])[0] == 200
        before = request(host.endpoint, '/api/state')[1]
        app.kernel.root.disable('ui-default')
        status, error = request(host.endpoint, '/api/commands/step', {'_ui': {'service': row['service'], 'generation': row['generation']}})
        assert status == 409 and error['code'] == 'UI_STALE_REGISTRATION'
        assert request(host.endpoint, '/api/state')[1]['tick'] == before['tick']
        status, error = request(host.endpoint, row['descriptor']['entry'])
        assert status == 409 and error['code'] == 'UI_STALE_REGISTRATION'
        def setup(ctx):
            ctx.provide('ui.shell', dict(schema='gatecar.ui.v1', kind='shell', title='Replacement', html='<!doctype html><main>Replacement shell</main>'))
        app.kernel.root.register(Plugin('replacement-ui', setup, provides=(Service('ui.shell'),)))
        app.kernel.root.enable('replacement-ui')
        assert request(host.endpoint, '/')[1] == b'<!doctype html><main>Replacement shell</main>'
        assert len(request(host.endpoint, '/api/ui')[1]['contributions']) == 1


@pytest.mark.parametrize('provider', ['storage.file', 'storage.memory'])
def test_storage_provider_replaced_by_config_without_changing_consumer(provider, tmp_path):
    value = config('browser.json', tmp_path)
    value['builtins'] = [provider if name == 'storage.file' else name for name in value['builtins']]
    with Application(value, ROOT/'examples') as app:
        host = app.kernel.root.get('transport.http')
        assert request(host.endpoint, '/api/commands/run', {'ticks': 2})[0] == 200
        saved = request(host.endpoint, '/api/commands/save', {'key': 'acceptance'})[1]
        store = app.kernel.root.get('storage.documents')
        assert store.get('acceptance') == saved
        saved['engine']['status'] = 'mutated consumer copy'
        assert store.get('acceptance')['engine']['status'] != 'mutated consumer copy'
    with Application(value, ROOT/'examples') as app:
        stored = app.kernel.root.get('storage.documents').get('acceptance')
        if provider == 'storage.file':
            assert stored['tick'] == 2
        else:
            assert stored is None


def test_composed_browser_controls_and_plugin_unload(tmp_path):
    playwright = pytest.importorskip('playwright.sync_api')
    screenshots = ROOT/'build/verification'
    screenshots.mkdir(parents=True, exist_ok=True)
    with Application(config('browser.json', tmp_path), ROOT/'examples') as app:
        host = app.kernel.root.get('transport.http')
        with playwright.sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': 1280, 'height': 900})
                page_errors = []
                console_errors = []
                page.on('pageerror', lambda error: page_errors.append(str(error)))
                page.on('requestfailed', lambda request: page_errors.append(request.url+': '+str(request.failure)))
                page.on('console', lambda message: console_errors.append(message.text) if message.type == 'error' else None)
                page.goto(host.endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true')
                native=page.locator('iframe[data-workbench-page="simulation"]').element_handle().content_frame()
                native.wait_for_function('()=>window.__threewheelTest?.get3d()?.modelLoaded')
                page.get_by_role('button',name='设置',exact=True).click()
                page.get_by_role('button', name='检查更新', exact=True).wait_for()
                assert page.get_by_label('应用更新状态', exact=True).is_visible()
                page.get_by_role('button',name='服务与执行链',exact=True).click()
                page.get_by_role('button', name='运行', exact=True).wait_for()
                page.wait_for_function("document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.viewReady === 'true'")
                page.wait_for_function("Number(document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.renderFrames) > 0")
                page.wait_for_function("document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.modelLoaded === 'true'")
                assert page.locator('[data-ui-service]').count() == 8
                page.get_by_text('步数：0', exact=True).wait_for()
                page.screenshot(path=str(screenshots/'composition-browser-initial.png'), full_page=True)
                page.get_by_role('button', name='运行', exact=True).click()
                page.get_by_text('步数：20', exact=True).wait_for()
                page.get_by_text('时间：0.100 s', exact=True).wait_for()
                page.screenshot(path=str(screenshots/'composition-browser-run.png'), full_page=True)
                page.get_by_role('button', name='暂停', exact=True).click()
                page.get_by_text('状态：paused', exact=True).wait_for()
                page.get_by_role('button', name='单步', exact=True).click()
                page.get_by_text('步数：21', exact=True).wait_for()
                page.screenshot(path=str(screenshots/'composition-browser-step.png'), full_page=True)
                page.get_by_role('button', name='复位', exact=True).click()
                page.get_by_text('步数：0', exact=True).wait_for()
                page.screenshot(path=str(screenshots/'composition-browser-reset.png'), full_page=True)
                page.get_by_label('控制器源码', exact=True).fill("def step(sensors, state):\n    return {'left_speed_m_s': .2, 'right_speed_m_s': .2, 'enabled': True}\n")
                page.get_by_role('button', name='载入控制器并复位', exact=True).click()
                page.get_by_text('控制器已载入；可回到运行控制执行。', exact=True).wait_for()
                assert request(host.endpoint, '/api/state')[1]['engine']['config']['mode'] == 'user_code'
                page.get_by_role('button', name='运行', exact=True).click()
                page.get_by_text('步数：20', exact=True).wait_for()
                native = request(host.endpoint, '/api/state')[1]['engine']
                assert native['state']['speed_m_s'] > 0
                page.wait_for_function("Number(document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.trajectoryPoints) > 0")
                page.screenshot(path=str(screenshots/'composition-browser-editor-run.png'), full_page=True)
                page.get_by_role('button', name='保存本次回放', exact=True).click()
                page.wait_for_function("document.querySelector('[aria-label=\"回放记录\"]')?.options.length > 0")
                timeline=page.get_by_label('回放时间轴', exact=True)
                timeline.wait_for(state='visible')
                page.wait_for_function("document.querySelector('[aria-label=\"回放时间轴\"]')?.disabled === false")
                run_id=request(host.endpoint, '/api/replays')[1]['runs'][-1]['id']
                recorded=request(host.endpoint, '/api/commands/replays', {'action':'get','id':run_id})[1]
                first_time=recorded['frames'][0]['time_s']
                page.get_by_role('button', name='后一帧', exact=True).click()
                page.wait_for_function("document.querySelector('[aria-label=\"回放时间轴\"]')?.value === '1'")
                timeline.evaluate("element => {element.value=element.max;element.dispatchEvent(new Event('input',{bubbles:true}));}")
                page.wait_for_function("Number(document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.displayTime) === .1")
                timeline.evaluate("element => {element.value='0';element.dispatchEvent(new Event('input',{bubbles:true}));}")
                page.wait_for_function("time => Number(document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.displayTime) === time", arg=first_time)
                page.get_by_role('button', name='轨迹视图', exact=True).click()
                page.screenshot(path=str(screenshots/'composition-browser-replay-scrub.png'), full_page=True)
                page.get_by_role('button', name='返回实时', exact=True).click()
                page.get_by_label('场地插件', exact=True).select_option('scene.room')
                page.get_by_label('控制器插件', exact=True).select_option('controller.shared')
                page.get_by_label('传感器处理链配置', exact=True).fill('[{"service":"sensor.gyro-noise","parameters":{"bias_deg_s":0,"std_deg_s":0}}]')
                page.get_by_role('button', name='应用模块并复位', exact=True).click()
                page.get_by_text('模块已应用并复位。', exact=True).wait_for()
                selected=request(host.endpoint, '/api/catalog')[1]['selected']
                assert selected['scene'] == 'scene.room'
                assert selected['controller']['service'] == 'controller.shared'
                assert selected['processors'][0]['service'] == 'sensor.gyro-noise'
                page.get_by_label('车型引擎', exact=True).select_option('engine.steering')
                page.get_by_role('button', name='应用模块并复位', exact=True).click()
                page.wait_for_function("document.querySelector('[aria-label=\"控制器源码\"]')?.value.includes('steer_deg')")
                assert request(host.endpoint, '/api/state')[1]['engine']['drive_model'] == 'front_steer'
                page.get_by_role('button', name='运行', exact=True).click()
                page.get_by_text('步数：20', exact=True).wait_for()
                assert request(host.endpoint, '/api/state')[1]['engine']['state']['speed_m_s'] > 0
                page.screenshot(path=str(screenshots/'composition-browser-steering.png'), full_page=True)
                page.get_by_text('高级分发设置', exact=True).click()
                page.get_by_label('插件分发源', exact=True).fill('[{"name":"acceptance","url":"https://example.invalid/plugins"}]')
                page.get_by_role('button', name='保存分发源', exact=True).click()
                page.get_by_text('分发源已保存。', exact=True).wait_for()
                assert request(host.endpoint, '/api/market')[1]['sources'][0]['name'] == 'acceptance'
                def setup(ctx):
                    ctx.provide('ui.panel.acceptance', {
                        'schema': 'gatecar.ui.v1', 'kind': 'panel', 'title': 'Lifecycle acceptance',
                        'entry': 'acceptance.js', 'assets': {'acceptance.js': {
                            'mime': 'text/javascript',
                            'body': "export function mount(ctx) {ctx.element.textContent='Temporary acceptance panel';ctx.cleanup(()=>window.acceptancePanelReleased=true);}"
                        }}
                    })
                app.kernel.root.register(Plugin('acceptance-ui', setup, provides=(Service('ui.panel.acceptance'),)))
                app.kernel.root.enable('acceptance-ui')
                page.get_by_text('Temporary acceptance panel', exact=True).wait_for()
                # Registration refresh may rebuild the advanced viewport. Let
                # its real CAD request finish before revoking it again.
                page.wait_for_function("document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.modelLoaded === 'true'")
                assert page.locator('[data-ui-service]').count() == 9
                app.kernel.root.disable('acceptance-ui')
                page.wait_for_function('window.acceptancePanelReleased === true')
                assert page.locator('[data-ui-service]').count() == 8
                page.wait_for_function("document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.modelLoaded === 'true'")
                page.screenshot(path=str(screenshots/'composition-browser-unload.png'), full_page=True)
                assert page_errors == []
                assert console_errors == []
            finally:
                browser.close()
