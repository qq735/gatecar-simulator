"""Real package and HTTP workflows for large and local installations."""
import hashlib
import http.client
import io
import json
from pathlib import Path
import threading
import time
import zipfile
import subprocess
import sys
from contextlib import contextmanager

import pytest

from gatecar_plugins.plugin_host import PluginHost
from gatecar_plugins.plugin_market import MarketSettings
from gatecar_plugins.scenario_plugins import PluginLibrary, SCHEMA, normalize_import
from threewheel.server import Server
from track import Track

ASSISTANT = '/api/plugin-assistant/v1'
SOURCE = 'def setup(host):\n    host.provide("test:installed", True)\n'


def plugin(folder, identifier='local-demo', version='1.0.0', source=SOURCE):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'gatecar-plugin.json').write_text(json.dumps(dict(
        schema='gatecar.plugin.v1', id=identifier, name='本地安装测试',
        version=version, entry='plugin.py')), encoding='utf-8')
    (folder / 'plugin.py').write_text(source, encoding='utf-8')
    return folder


def package(path, *, megabytes=0, compressed=False, many_files=False):
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED) as bundle:
        bundle.writestr('repo/gatecar-plugin.json', json.dumps(dict(
            schema='gatecar.plugin.v1', id='large-demo', name='大包测试',
            version='1.0.0', entry='plugin.py')))
        bundle.writestr('repo/plugin.py', SOURCE)
        with bundle.open('repo/assets/large.bin', 'w') as output:
            for _ in range(megabytes):
                output.write(b'X' * 1048576)
        if many_files:
            for index in range(4001):
                bundle.writestr(f'repo/assets/{index}.txt', str(index))
    return path


@pytest.fixture
def running(tmp_path):
    project=Path(__file__).resolve().parents[2]
    with Server(('127.0.0.1',0),Track(project/'threewheel/data/course.json'),
                unified=True,plugin_dir=tmp_path/'profile') as server:
        runtime=server.plugins
        runtime.server_port=server.server_port
        runtime.service_actions=runtime.expire
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:yield runtime
        finally:server.shutdown();worker.join()


def call(server, path, data=None, *, origin=None, timeout=60):
    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=timeout)
    try:
        headers = {'Content-Type': 'application/json'}
        if origin:headers['Origin'] = origin
        connection.request('GET' if data is None else 'POST', path,
                           body=None if data is None else json.dumps(data).encode(), headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def upload(server, path):
    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=60)
    try:
        with path.open('rb') as source:
            connection.request('POST', ASSISTANT + '/upload', body=source,
                               headers={'Content-Type': 'application/zip', 'Content-Length': str(path.stat().st_size)})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_upload_progress_is_live_isolated_and_cleared(running, tmp_path):
    data = package(tmp_path / 'progress.zip', megabytes=3).read_bytes()
    key = '9' * 32
    header = 'X-GateCar-Transfer'

    def progress(token):
        with contextmanager_connection() as client:
            client.request('GET', ASSISTANT + '/progress', headers={header: token})
            response = client.getresponse()
            assert response.status == 200
            return json.loads(response.read())

    @contextmanager
    def contextmanager_connection():
        client = http.client.HTTPConnection('127.0.0.1', running.server_port, timeout=6)
        try:
            yield client
        finally:
            client.close()

    with contextmanager_connection() as sending:
        sending.putrequest('POST', ASSISTANT + '/upload')
        sending.putheader('Content-Type', 'application/zip')
        sending.putheader('Content-Length', str(len(data)))
        sending.putheader(header, key)
        sending.endheaders()
        split = 1024 * 1024
        sending.send(data[:split])
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            snapshot = progress(key)
            if snapshot.get('loaded') == split:
                break
            time.sleep(.02)
        assert snapshot == dict(stage='upload', loaded=split, total=len(data))
        assert progress('8' * 32) == {}
        sending.send(data[split:])
        response = sending.getresponse()
        assert response.status == 200
        review = json.loads(response.read())
    assert progress(key) == {}
    assert call(running, ASSISTANT + '/discard', {'confirmation':review['confirmation']})[0] == 200


def test_large_zip_upload_installs_without_old_32mb_cap(running, tmp_path):
    path = package(tmp_path / 'large.zip', megabytes=33)
    assert path.stat().st_size > 32 * 1048576
    status, review = upload(running, path)
    assert status == 200, review
    status, result = call(running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})
    assert status == 201, result
    installed = running.plugins.plugin_root / 'large-demo'
    assert (installed / 'assets/large.bin').stat().st_size == 33 * 1048576
    assert running.plugin_host.list()[0]['enabled'] is False
    assert running.plugin_host.enable('large-demo')
    assert running.plugin_host.provides()['test:installed'] is True


def test_expansion_and_file_count_are_not_fixed_format_limits(tmp_path):
    path = package(tmp_path / 'expanded.zip', megabytes=129, compressed=True, many_files=True)
    library = PluginLibrary(tmp_path / 'library.json', tmp_path / 'installed')
    library.install(path)
    target = library.plugin_root / 'large-demo/assets'
    assert (target / 'large.bin').stat().st_size == 129 * 1048576
    assert len(list(target.iterdir())) == 4002


def test_local_review_is_a_snapshot_and_same_version_can_be_replaced(running, tmp_path):
    source = plugin(tmp_path / 'source')
    status, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    assert status == 200, review
    (source / 'plugin.py').write_text('changed after inspection', encoding='utf-8')
    status, result = call(running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})
    assert status == 201, result
    installed = running.plugins.plugin_root / 'local-demo/plugin.py'
    assert installed.read_text(encoding='utf-8') == SOURCE
    assert running.plugin_host.enable('local-demo')
    replacement = SOURCE + '\n# new code, same manifest version\n'
    (source / 'plugin.py').write_text(replacement, encoding='utf-8')
    status, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    status, result = call(running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})
    assert status == 201, result
    assert installed.read_text(encoding='utf-8') == replacement
    assert running.plugin_host.list()[0]['enabled'] is False
    assert source.is_dir()
    call(running, '/api/plugins/v1/remove', {'id': 'local-demo'})
    assert source.is_dir()


def test_discard_and_expiry_remove_staging(running, tmp_path):
    source = plugin(tmp_path / 'source')
    _, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    token = review['confirmation']
    stage = running.assistant_reviews[token][1].directory
    assert stage.is_dir()
    assert call(running, ASSISTANT + '/discard', {'confirmation': token})[0] == 200
    assert not stage.exists()
    assert call(running, ASSISTANT + '/confirm', {'confirmation': token})[0] == 400
    _, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    token = review['confirmation']
    entry = running.assistant_reviews[token]
    stage = entry[1].directory
    running.assistant_reviews[token] = (time.monotonic() - 1, *entry[1:])
    running.service_actions()
    assert not stage.exists()
    assert not running.assistant_reviews


def test_local_and_upload_endpoints_reject_cross_origin(running, tmp_path):
    source = plugin(tmp_path / 'source')
    for endpoint in ('/local', '/upload', '/discard'):
        status, _ = call(running, ASSISTANT + endpoint, {'path': str(source)}, origin='https://outside.example')
        assert status == 403
    assert running.plugins.list() == []
    assert not running.assistant_reviews


def test_more_than_32_installed_plugins_survive_restart(tmp_path):
    library = PluginLibrary(tmp_path / 'library.json', tmp_path / 'installed')
    for index in range(33):
        library.install(plugin(tmp_path/f'source-{index}',identifier=f'code-{index}'))
    assert len(PluginLibrary(library.path, library.plugin_root).list()) == 33


def test_configured_quota_still_rejects_oversized_package(tmp_path, monkeypatch):
    import gatecar_plugins.scenario_plugins as scenario_plugins
    path = package(tmp_path / 'limited.zip', megabytes=1)
    monkeypatch.setattr(scenario_plugins, 'MAX_ARCHIVE_BYTES', 1024)
    with pytest.raises(ValueError, match='本机配置上限'):
        normalize_import(path)


def test_path_traversal_still_rejected_on_new_upload_endpoint(running, tmp_path):
    path = tmp_path / 'bad.zip'
    with zipfile.ZipFile(path, 'w') as bundle:
        bundle.writestr('../escape.py', 'bad')
    status, result = upload(running, path)
    assert status == 400
    assert '不安全' in result['error']
    assert running.plugins.list() == []


def test_github_download_streams_a_large_package(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import gatecar_plugins.plugin_assistant as plugin_assistant
    path = package(tmp_path / 'download.zip', megabytes=33)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', str(path.stat().st_size))
            self.end_headers()
            with path.open('rb') as source:
                while chunk := source.read(1048576):
                    self.wfile.write(chunk)

        def log_message(self, *args):pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            monkeypatch.setattr(plugin_assistant, 'github_archive_url',
                                lambda value: f'http://127.0.0.1:{server.server_port}/plugin.zip')
            item = plugin_assistant.download_plugin('https://github.com/demo/repo')
            library = PluginLibrary(tmp_path / 'library.json', tmp_path / 'installed')
            library.install(item)
            target = library.plugin_root / 'large-demo/assets/large.bin'
            with target.open('rb') as stream:
                assert hashlib.file_digest(stream, 'sha256').hexdigest() == hashlib.sha256(b'X' * (33 * 1048576)).hexdigest()
            item.close()
        finally:
            server.shutdown()
            worker.join()


def test_legacy_oversized_body_rejected_before_reading(running):
    # No body is sent: the server must reject the header rather than wait/read it.
    connection = http.client.HTTPConnection('127.0.0.1', running.server_port, timeout=2)
    try:
        connection.putrequest('POST', '/api/plugins/v1/import')
        connection.putheader('Content-Type', 'application/json')
        connection.putheader('Content-Length', str(65 * 1048576))
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == 413
        assert 'ZIP' in json.loads(response.read())['error']
    finally:
        connection.close()


def test_local_json_limits_match_archive_declaration_limits(running, tmp_path):
    declaration = tmp_path / 'gatecar-plugin.json'
    declaration.write_text(' ' * 65537, encoding='utf-8')
    status, result = call(running, ASSISTANT + '/local', {'path': str(declaration)})
    assert status == 400 and '64 KB' in result['error']
    track = tmp_path / 'gatecar-track.json'
    with track.open('wb') as output:output.truncate(4 * 1048576 + 1)
    status, result = call(running, ASSISTANT + '/local', {'path': str(track)})
    assert status == 400 and '4 MB' in result['error']


def test_cleanup_failure_does_not_stop_http_and_is_retried(running, tmp_path, monkeypatch):
    source = plugin(tmp_path / 'source')
    _, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    entry = running.assistant_reviews[review['confirmation']]
    package = entry[1]
    stage = package.directory
    original = package.close
    monkeypatch.setattr(package, 'close', lambda: (_ for _ in ()).throw(PermissionError('file busy')))
    status, result = call(running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})
    assert status == 201, result
    assert call(running, '/api/state', timeout=2)[0] == 200
    assert stage.is_dir()
    monkeypatch.setattr(package, 'close', original)
    running.service_actions()
    assert not stage.exists()
    assert not running.cleanup_pending


def test_package_copy_does_not_block_simulation(running, tmp_path, monkeypatch):
    import gatecar_plugins.scenario_plugins as scenario_plugins
    source = plugin(tmp_path / 'source')
    _, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    entered, release = threading.Event(), threading.Event()
    original = scenario_plugins.copy_directory

    def slow_copy(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(scenario_plugins, 'copy_directory', slow_copy)
    result = []
    worker = threading.Thread(target=lambda: result.append(call(
        running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})))
    worker.start()
    try:
        assert entered.wait(5)
        assert call(running, '/api/state', timeout=2)[0] == 200
    finally:
        release.set()
        worker.join(15)
    assert result[0][0] == 201, result


def test_closing_runtime_cancels_an_install_prepared_outside_lock(running,tmp_path,monkeypatch):
    source=plugin(tmp_path/'shutdown-source')
    _,review=call(running,ASSISTANT+'/local',{'path':str(source)})
    entered,release=threading.Event(),threading.Event()
    original=running.plugins.prepare
    @contextmanager
    def pause_before_commit(*args,**kwargs):
        with original(*args,**kwargs) as package:
            entered.set();assert release.wait(10)
            yield package
    monkeypatch.setattr(running.plugins,'prepare',pause_before_commit)
    result=[]
    worker=threading.Thread(target=lambda:result.append(call(running,ASSISTANT+'/confirm',{'confirmation':review['confirmation']})))
    worker.start()
    try:
        assert entered.wait(5)
        running.close()
    finally:release.set();worker.join(15)
    assert result[0][0]==400
    assert running.plugins.list()==[]
    assert not (running.plugins.plugin_root/'local-demo').exists()


def test_market_save_failure_rolls_back_update_and_enabled_state(running, tmp_path, monkeypatch):
    source = plugin(tmp_path / 'source')
    _, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    assert call(running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})[0] == 201
    assert running.plugin_host.enable('local-demo')
    target = running.plugins.plugin_root / 'local-demo/plugin.py'
    registry = running.plugins.path.read_bytes()
    plugin(source, version='1.1.0', source=SOURCE + '\n# updated\n')
    _, review = call(running, ASSISTANT + '/local', {'path': str(source)})
    monkeypatch.setattr(running.market, 'save', lambda value: (_ for _ in ()).throw(OSError('metadata is read-only')))
    status, _ = call(running, ASSISTANT + '/confirm', {'confirmation': review['confirmation']})
    assert status == 500
    assert target.read_text(encoding='utf-8') == SOURCE
    assert running.plugins.path.read_bytes() == registry
    assert running.plugin_host.list()[0]['enabled'] is True
    assert running.plugin_host.provides()['test:installed'] is True


def test_legacy_install_clears_stale_market_receipt(running, tmp_path):
    import base64
    running.market.save(dict(sources=[], receipts={'large-demo': {'version':'1.0.0'}}))
    path = package(tmp_path / 'legacy.zip')
    status, result = call(running, '/api/plugins/v1/import', dict(
        format='gatecar.archive.v1', archive_base64=base64.b64encode(path.read_bytes()).decode()))
    assert status == 201, result
    assert 'large-demo' not in running.market.load()['receipts']


def test_manifest_owns_nested_track_example(tmp_path):
    source = plugin(tmp_path / 'source')
    (source / 'examples').mkdir()
    (source / 'examples/gatecar-track.json').write_text('{}', encoding='utf-8')
    item = normalize_import(source)
    try:assert item['kind'] == 'code' and item['id'] == 'local-demo'
    finally:item.close()


@pytest.mark.parametrize('filename', ['CON', 'NUL.txt', 'assets/file.txt:stream', 'assets/trailing.'])
def test_windows_device_and_stream_paths_rejected(running, tmp_path, filename):
    path = tmp_path / 'unsafe.zip'
    with zipfile.ZipFile(path, 'w') as bundle:bundle.writestr(filename, 'x')
    status, result = upload(running, path)
    assert status == 400 and '不安全' in result['error']


def test_failed_recovery_keeps_old_plugin_backup(tmp_path, monkeypatch):
    source = plugin(tmp_path / 'source')
    library = PluginLibrary(tmp_path / 'library.json', tmp_path / 'installed')
    library.install(source)
    plugin(source, version='1.1.0', source=SOURCE + '\n# new\n')
    original_rename = Path.rename

    def fail_recovery(path, target):
        if path.name == 'local-demo' and Path(target).name == 'failed-new':
            raise PermissionError('locked new plugin')
        return original_rename(path, target)

    monkeypatch.setattr(Path, 'rename', fail_recovery)
    monkeypatch.setattr(library, '_save', lambda value: (_ for _ in ()).throw(OSError('save failed')))
    with pytest.raises(RuntimeError, match='备份保留'):
        library.replace(source)
    backups = list(tmp_path.glob('gatecar-update-*/old/plugin.py'))
    assert len(backups) == 1 and backups[0].read_text(encoding='utf-8') == SOURCE
    assert library.get('local-demo')['plugin']['version'] == '1.0.0'


