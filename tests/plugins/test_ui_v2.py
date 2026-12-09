from pathlib import Path

import pytest

from gatecar_kernel import Kernel, Plugin, Service
from gatecar_plugins.assembly import package_plugin
from gatecar_plugins.ui import UIHost, UIStaleError, legacy_contributions


ROOT = Path(__file__).resolve().parents[2]


def contribution(kind='panel', title='First'):
    return dict(schema='gatecar.ui.v1', kind=kind, title=title, entry='main.js',
                assets={'main.js': {'body': 'export function mount() {}', 'mime': 'text/javascript'}})


def publish(scope, identifier, value, service='ui.panel.test'):
    def setup(ctx): ctx.provide(service, value)
    scope.register(Plugin(identifier, setup, provides=(Service(service),)))
    scope.enable(identifier)


def test_reload_generations_invalidate_assets_and_old_panel_requests():
    kernel = Kernel()
    host = UIHost(kernel.root)
    notices = []
    listener = host.watch(notices.append)
    try:
        publish(kernel.root, 'first-ui', contribution())
        row = host.catalog()['contributions'][0]
        assert host.asset(row['descriptor']['entry']) == (b'export function mount() {}', 'text/javascript')
        kernel.root.disable('first-ui')
        with pytest.raises(UIStaleError) as failure:
            host.assert_current(row['service'], row['generation'])
        assert failure.value.code == 'UI_STALE_REGISTRATION'
        assert notices[-1]['invalidated'] == [{'service': row['service'], 'generation': row['generation']}]
        publish(kernel.root, 'first-ui', contribution(title='Replacement'))
        replacement = host.catalog()['contributions'][0]
        assert replacement['generation'] > row['generation']
        with pytest.raises(UIStaleError): host.asset(row['descriptor']['entry'])
        assert host.require(replacement['service'], replacement['generation'])['title'] == 'Replacement'
        listener.close()
        previous = len(notices)
        kernel.root.disable('first-ui')
        host.sync()
        assert len(notices) == previous
    finally:
        host.close()
        kernel.close()


def test_default_ui_is_v2_package_and_shell_can_be_replaced():
    kernel = Kernel()
    host = UIHost(kernel.root)
    try:
        plugin = package_plugin(ROOT/'examples/plugins/ui-default')
        kernel.root.register(plugin)
        kernel.root.enable(plugin.id)
        catalog = host.catalog()
        assert {r['descriptor']['kind'] for r in catalog['contributions']} >= {'shell', 'page', 'panel', 'editor', 'menu'}
        assert '/ui/v2-ui.js' in host.shell()
        controls = next(r for r in catalog['contributions'] if r['service'] == 'ui.panel.controls')
        assert b'ctx.command' in host.asset(controls['descriptor']['entry'])[0]
        kernel.root.disable(plugin.id)
        publish(kernel.root, 'new-shell', dict(schema='gatecar.ui.v1', kind='shell', title='Alternative', html='<main>Alternative</main>'), 'ui.shell')
        assert host.shell() == '<main>Alternative</main>'
        assert len(host.catalog()['contributions']) == 1
    finally:
        host.close()
        kernel.close()


@pytest.mark.parametrize('kind', ['page', 'panel', 'menu', 'editor'])
def test_all_contribution_types_are_discovered_and_removed(kind):
    kernel = Kernel()
    host = UIHost(kernel.root)
    try:
        publish(kernel.root, 'ui-example', contribution(kind), 'ui.'+kind+'.example')
        assert host.catalog()['contributions'][0]['descriptor']['kind'] == kind
        kernel.root.disable('ui-example')
        assert host.catalog()['contributions'] == []
    finally:
        host.close()
        kernel.close()


def test_asset_paths_cannot_escape_registration():
    kernel = Kernel()
    host = UIHost(kernel.root)
    try:
        publish(kernel.root, 'ui-example', contribution())
        row = host.catalog()['contributions'][0]
        prefix = row['descriptor']['entry'].rsplit('/', 1)[0]
        for path in ('../secret', '%2e%2e/secret', 'C:%5csecret', 'main.js%0d%0a'):
            with pytest.raises((ValueError, FileNotFoundError)):
                host.asset(prefix+'/'+path)
    finally:
        host.close()
        kernel.close()


def test_legacy_panels_keep_isolated_endpoint_and_stable_generations():
    class Legacy:
        def __init__(self): self.entries = {'panel:old/help': {'title': 'Help'}}
        def provides(self): return self.entries
    legacy = Legacy()
    host = UIHost(legacy=legacy)
    row = host.catalog()['contributions'][0]
    assert row['descriptor']['legacy']
    assert row['descriptor']['entry'] == '/api/plugin-panel?id=old%2Fhelp'
    assert host.catalog()['contributions'][0]['generation'] == row['generation']
    legacy.entries.clear()
    assert host.catalog()['contributions'] == []
    with pytest.raises(UIStaleError): host.require(row['service'], row['generation'])
    host.close()


def test_close_removes_contributions_and_notifies_then_closes_watchers():
    kernel = Kernel()
    host = UIHost(kernel.root)
    notices = []
    host.watch(notices.append)
    publish(kernel.root, 'ui-example', contribution())
    row = host.catalog()['contributions'][0]
    host.close()
    host.close()
    assert notices[-1]['invalidated'][0]['generation'] == row['generation']
    assert host.catalog()['contributions'] == []
    with pytest.raises(UIStaleError): host.require(row['service'], row['generation'])
    with pytest.raises(RuntimeError): host.watch(notices.append)
    kernel.close()


def test_browser_unmount_releases_listeners_subscriptions_timers_and_late_mounts():
    """Exercise the real ES-module SDK and browser DOM, not a DOM mock."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    playwright = pytest.importorskip('playwright.sync_api')
    sdk = (ROOT/'gatecar_plugins/web/v2-ui.js').read_bytes()
    module = b'''export function mount(ctx) {
      ctx.element.textContent = 'Mounted panel';
      ctx.listen(window, 'plugin-event', () => window.hits++);
      ctx.subscribe('state', () => window.states++);
      ctx.interval(() => window.beats++, 20);
      return () => window.unmounted++;
    }'''
    late = b'''export async function mount(ctx) {
      window.mountStarted = true;
      await new Promise(resolve => window.finishMount = resolve);
      return () => window.lateUnmounted++;
    }
    export function on_sim_event() { throw Error('Late mount must not subscribe'); }'''
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            body, mime = {
                '/': (b'<!doctype html><title>UI lifecycle</title><main id="root"></main>', 'text/html'),
                '/sdk.js': (sdk, 'text/javascript'),
                '/panel.js': (module, 'text/javascript'),
                '/late.js': (late, 'text/javascript'),
                '/favicon.ico': (b'', 'image/x-icon'),
            }.get(self.path, (b'Not found', 'text/plain'))
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}')
                page.wait_for_load_state('networkidle')
                page.evaluate('''async () => {
                  const {createUIHost} = await import('/sdk.js');
                  window.hits=0; window.states=0; window.beats=0; window.unmounted=0; window.lateUnmounted=0; window.uiErrors=[];
                  window.host=createUIHost({root:document.querySelector('#root'),onError:e=>window.uiErrors.push(e.message)});
                  window.catalog=(generation,entry='/panel.js')=>({contributions:[{service:'ui.panel.example',generation,descriptor:{kind:'panel',title:'Example',entry}}]});
                  await host.refresh(catalog(1));
                  host.emit('state',{}); window.dispatchEvent(new Event('plugin-event'));
                }''')
                assert page.evaluate('({hits,states,...host.diagnostics()})') == {'hits': 1, 'states': 1, 'mounts': 1, 'subscriptions': 1, 'closed': False}
                page.wait_for_function('window.beats > 0')
                page.evaluate('''async () => {
                  await host.refresh({contributions:[]});
                  window.before=beats;
                  host.emit('state',{}); window.dispatchEvent(new Event('plugin-event'));
                }''')
                page.wait_for_timeout(70)
                assert page.evaluate('({hits,states,unmounted,stable:beats===before,...host.diagnostics()})') == {'hits': 1, 'states': 1, 'unmounted': 1, 'stable': True, 'mounts': 0, 'subscriptions': 0, 'closed': False}
                page.evaluate('''async () => { await host.refresh(catalog(2)); host.emit('state',{}); window.dispatchEvent(new Event('plugin-event')); }''')
                assert page.evaluate('({hits,states})') == {'hits': 2, 'states': 2}
                page.evaluate('''() => { window.pending=host.refresh(catalog(3,'/late.js')); }''')
                page.wait_for_function('window.mountStarted === true')
                page.evaluate('''async () => { await host.refresh({contributions:[]}); finishMount(); await pending; }''')
                assert page.evaluate('({lateUnmounted,uiErrors,...host.diagnostics()})') == {'lateUnmounted': 1, 'uiErrors': [], 'mounts': 0, 'subscriptions': 0, 'closed': False}
                page.evaluate('host.close()')
                assert page.evaluate('host.diagnostics().closed')
                screenshot = ROOT/'build/verification/v2-ui-lifecycle.png'
                screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(screenshot), full_page=True)
                assert errors == []
            finally:
                browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
