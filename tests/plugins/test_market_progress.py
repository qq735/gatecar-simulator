"""The stock market reports request-scoped progress before a plugin is enabled."""
import io
import json
import threading
import zipfile

from playwright.sync_api import expect, sync_playwright

from gatecar_plugins import plugin_assistant
from gatecar_plugins.assembly import Application
from test_workbench_viewport import ROOT, browser_configuration


def test_market_progress_without_enabled_plugins(tmp_path, monkeypatch):
    manifest = dict(schema='gatecar.plugin.v1', id='progress-example', name='本机进度测试',
                    version='1.0.0', entry='entry.py')
    path = tmp_path / 'test.zip'
    with zipfile.ZipFile(path, 'w') as package:
        package.writestr('gatecar-plugin.json', json.dumps(manifest))
        package.writestr('entry.py', 'def setup(host): pass\n')
        package.writestr('fixture.bin', bytes(3 * 1048576))
    release = threading.Event()

    class Response(io.BytesIO):
        headers = {}

        def read(self, size=-1):
            if self.tell() and not release.wait(15):
                raise TimeoutError('Test download timed out')
            return super().read(size)

    def download(request, **kwargs):
        assert request.full_url == 'https://codeload.github.com/example/test/zip/HEAD'
        return Response(path.read_bytes())

    monkeypatch.setattr(plugin_assistant.opener, 'open', download)
    with Application(browser_configuration(tmp_path/'app'), ROOT/'examples') as app, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={'width': 1040, 'height': 780})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(app.kernel.root.get('transport.http').endpoint)
            page.get_by_role('button', name='插件市场', exact=True).click()
            page.get_by_role('button', name='安装插件', exact=True).click()
            market = page.frame_locator('iframe[data-workbench-page="market"]')
            bar = market.get_by_role('progressbar')
            market.locator('#githubUrl').fill('https://github.com/example/test')
            market.get_by_role('button', name='检查安装包').click()
            expect(bar).to_be_visible()
            expect(market.locator('#packageCount')).to_have_text('1.0 MiB')
            assert bar.get_attribute('value') is None
            release.set()
            expect(market.get_by_role('dialog')).to_be_visible()
            expect(bar).to_be_hidden()
            market.get_by_role('button', name='取消', exact=True).click()
            expect(market.locator('#marketStatus')).to_contain_text('已取消')
            market.locator('#localPackage').set_input_files(path)
            market.get_by_role('button', name='检查本地包').click()
            expect(market.get_by_role('dialog')).to_be_visible()
            market.get_by_role('button', name='安装', exact=True).click()
            expect(market.locator('#installedRows')).to_contain_text('本机进度测试')
            expect(bar).to_be_hidden()
            # Exercise the update button for an installed but disabled plugin.
            # Keep the first MiB in flight long enough to read the real counter.
            url = 'https://raw.githubusercontent.com/example/test/main/index.json'
            settings = app.kernel.root.get('application.workbench').plugins.market
            state = settings.load()
            state['sources'] = [dict(title='验收目录', url=url)]
            settings.save(state)
            newer = io.BytesIO()
            with zipfile.ZipFile(newer, 'w') as package:
                package.writestr('gatecar-plugin.json', json.dumps(dict(manifest, version='1.0.1')))
                package.writestr('entry.py', 'def setup(host): pass\n')
                package.writestr('payload.bin', bytes(3 * 1048576))
            metadata = dict(version='1.0.1', commit='a' * 40, github_url='https://github.com/example/test')
            offer = dict(id=manifest['id'], name=manifest['name'], kind='code', versions=[metadata])
            catalog = dict(schema='gatecar.market.v1', title='验收目录', plugins=[offer])

            tree_requests = []

            def update(request, **kwargs):
                if request.full_url == url:
                    return io.BytesIO(json.dumps(catalog).encode())
                if request.full_url == 'https://api.github.com/repos/example/test/git/trees/' + metadata['commit'] + '?recursive=1':
                    tree_requests.append(request.full_url)
                    raise OSError('Simulate an unavailable tree API')
                assert request.full_url == 'https://codeload.github.com/example/test/zip/' + metadata['commit']
                stream = Response(newer.getvalue())
                stream.headers = {'Content-Length': str(len(newer.getvalue()))}
                return stream

            monkeypatch.setattr(plugin_assistant.opener, 'open', update)
            release.clear()
            market.get_by_role('button', name='检查插件更新', exact=True).click()
            check = market.get_by_role('button', name='检查更新包', exact=True)
            check.click()
            expect(bar).to_have_attribute('value', '33')
            expect(market.locator('#packageCount')).to_contain_text('1.0 MiB / 3.0 MiB')
            release.set()
            expect(market.get_by_role('dialog')).to_be_visible()
            expect(market.locator('#installDetails')).to_contain_text('完整包')
            assert len(tree_requests) == 1
            market.get_by_role('button', name='取消', exact=True).click()
            expect(check).to_be_enabled()
            expect(bar).to_be_hidden()
            market.get_by_role('button', name='完整下载', exact=True).click()
            market.get_by_role('button', name='安装', exact=True).click()
            expect(market.locator('#installedRows')).to_contain_text('1.0.1')
            assert len(tree_requests) == 1
            expect(check).to_have_count(0)
            expect(bar).to_be_hidden()
            assert not errors, errors
        finally:
            release.set()
            browser.close()
