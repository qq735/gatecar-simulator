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
            assert not errors, errors
        finally:
            release.set()
            browser.close()
