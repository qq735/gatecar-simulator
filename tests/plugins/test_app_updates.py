import hashlib
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
import zipfile

import pytest


def test_health_handoff_accepts_current_and_legacy_cache_only(tmp_path,monkeypatch):
    from gatecar_updates.manager import health_path
    monkeypatch.delenv('GATECAR_PLUGIN_HOME',raising=False)
    data=tmp_path/'data'
    current=data/'build/updates/app-updates'
    legacy=data/'build/plugin-profile/app-updates'
    for root in (current,legacy):
        marker=root/'installer.health.json'
        assert health_path(marker,current,data)==marker.resolve()
    with pytest.raises(ValueError,match='Invalid update health path'):
        health_path(data/'user-config.json',current,data)
    with pytest.raises(ValueError):
        health_path(legacy/'../outside.health.json',current,data)
    external=tmp_path/'custom-plugins'
    monkeypatch.setenv('GATECAR_PLUGIN_HOME',str(external))
    marker=external/'unified/app-updates/installer.health.json'
    assert health_path(marker,current,data)==marker.resolve()

from gatecar_updates.manager import API,Client,REPOSITORY,Updater,digest
from gatecar_version import VERSION

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def remote():
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as archive:archive.writestr('readme.txt',os.urandom(2*1024*1024))
    payload=data.getvalue()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.path=='/latest':body=json.dumps(self.server.release).encode()
            elif self.path.endswith('.sha256'):body=self.server.checksum
            else:body=self.server.payload
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers()
            try:
                for offset in range(0,len(body),16384):
                    self.wfile.write(body[offset:offset+16384]);self.wfile.flush()
                    if self.server.slow and len(body)>4096:time.sleep(.01)
            except (BrokenPipeError,ConnectionResetError):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.slow=False;server.payload=payload
    filename='gatecar-simulator.zip'
    server.checksum=(hashlib.sha256(payload).hexdigest()+'  '+filename+'\n').encode()
    major,minor,patch=map(int,VERSION.split('.'))
    tag=f'v{major}.{minor}.{patch+1}'
    server.release=dict(tag_name=tag,html_url='https://github.com/'+REPOSITORY+'/releases/tag/'+tag,
                        body='更新说明',draft=False,prerelease=False,assets=[
                            dict(name=name,size=size,state='uploaded',browser_download_url='https://github.com/'+REPOSITORY+'/releases/download/'+tag+'/'+name)
                            for name,size in [(filename,len(payload)),('gatecar-simulator.sha256',len(server.checksum))]])
    class LocalClient(Client):
        # Real HTTP streaming, served locally; the production repository URLs
        # and release-origin validation are still exercised unchanged.
        def open(self,url):
            path='/latest' if url==API else '/'+urlsplit(url).path.rsplit('/',1)[-1]
            return urlopen('http://127.0.0.1:'+str(server.server_port)+path,timeout=5)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield server,LocalClient()
    finally:server.shutdown();server.server_close();thread.join(5)


def finish(updater):
    updater.thread.join(10)
    assert not updater.thread.is_alive()
    return updater.status()


@pytest.mark.parametrize('desktop',[False,True],ids=['source-download','desktop-confirmation'])
def test_workbench_updates_show_the_current_action(remote,tmp_path,desktop):
    from gatecar_plugins.assembly import Application
    playwright=pytest.importorskip('playwright.sync_api')
    expect=playwright.expect

    server,client=remote
    config=json.loads((ROOT/'examples/browser.json').read_text(encoding='utf-8'))
    for name,folder in [('updates.github','updates'),('distribution.local','plugins'),('legacy.host','plugins'),
                        ('storage.file','data'),('storage.replays','replays')]:
        config.setdefault('parameters',{}).setdefault(name,{})['root']=str(tmp_path/folder)
    if desktop:
        for asset in server.release['assets']:
            for field in ('name','browser_download_url'):
                asset[field]=asset[field].replace('gatecar-simulator.zip','GateCar.exe').replace('gatecar-simulator.sha256','GateCar.exe.sha256')
        server.payload=b'MZ'+server.payload[2:]
        server.checksum=(hashlib.sha256(server.payload).hexdigest()+'  GateCar.exe\n').encode()
        server.release['assets'][1]['size']=len(server.checksum)
    with Application(config,ROOT/'examples') as app, playwright.sync_playwright() as runtime:
        updater=app.kernel.root.get('application.updates')
        updater.client=client
        updater.desktop=desktop
        updater.request_exit=(lambda:None) if desktop else None
        browser=runtime.chromium.launch()
        try:
            page=browser.new_page(accept_downloads=True)
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(app.kernel.root.get('transport.http').endpoint+'/#settings/updates')
            check=page.get_by_role('button',name='检查更新',exact=True)
            expect(check).to_be_visible()
            expect(page.get_by_label('插件分发源',exact=True)).to_be_hidden()
            save=page.get_by_role('link',name='保存更新包')
            expect(save).to_be_hidden()
            if not desktop:
                release=server.release
                server.release=dict(release,tag_name='v0.0.1',html_url=f'https://github.com/{REPOSITORY}/releases/tag/v0.0.1')
                check.click()
                expect(page.get_by_label('应用更新状态')).to_have_text('已是最新版本')
                server.release['prerelease']=True
                check.click()
                expect(page.get_by_label('应用更新状态')).to_have_text('更新失败')
                expect(check).to_be_visible()
                expect(page.get_by_role('button',name='重试下载')).to_be_hidden()
                server.release=release
            check.click()
            download=page.get_by_role('button',name='下载更新',exact=True)
            expect(download).to_be_visible()
            expect(check).to_be_hidden()
            recheck=page.get_by_role('button',name='重新检查',exact=True)
            expect(recheck).to_be_visible()
            if desktop:
                download.click()
            else:
                checksum=server.checksum
                server.checksum=b'wrong checksum'
                download.click()
                retry=page.get_by_role('button',name='重试下载')
                expect(retry).to_be_visible()
                expect(recheck).to_be_visible()
                server.checksum=checksum
                retry.click()
            expect(save).to_be_visible(timeout=15000)
            install=page.get_by_role('button',name='退出并安装更新',exact=True)
            if desktop:
                requests=[]
                page.on('request',lambda req:requests.append(req.post_data_json) if req.url.endswith('/api/commands/updates') else None)
                page.on('dialog',lambda dialog:dialog.dismiss())
                install.click()
                expect(install).to_be_enabled()
                assert not any(payload.get('action')=='install' for payload in requests)
                assert updater.status()['status']=='ready'
            else:
                expect(install).to_be_hidden()
                with page.expect_download() as saved:save.click()
                assert saved.value.suggested_filename=='gatecar-simulator.zip'
                assert saved.value.path().read_bytes()==server.payload
            server.release=dict(server.release,tag_name='v0.0.1',html_url=f'https://github.com/{REPOSITORY}/releases/tag/v0.0.1')
            recheck.click()
            expect(page.get_by_label('应用更新状态')).to_have_text('已是最新版本')
            expect(recheck).to_be_hidden()
            assert not errors
        finally:
            browser.close()


def test_release_check_download_checksum_and_settings_roundtrip(remote,tmp_path):
    server,client=remote
    with_update=Updater(tmp_path,client=client,current='1.3.0',desktop=False)
    with_update.check();assert finish(with_update)['status']=='available'
    with_update.download();state=finish(with_update)
    assert state['status']=='ready' and state['downloaded']==len(server.payload)
    ready=with_update.file()
    assert ready['path'].read_bytes()==server.payload
    assert ready['sha256']==hashlib.sha256(server.payload).hexdigest()
    with_update.settings(True)
    assert Updater(tmp_path,client=client).status()['auto_check']
    with pytest.raises(ValueError,match='源码'):with_update.install()
    with_update.close()


def test_current_release_does_not_offer_download(remote,tmp_path):
    server,client=remote
    updater=Updater(tmp_path,client=client,current=server.release['tag_name'].removeprefix('v'),desktop=False)
    updater.check();assert finish(updater)['status']=='current'
    with pytest.raises(ValueError):updater.download()
    assert not updater.cache.exists()


@pytest.mark.parametrize('problem',['hash','truncated','origin','prerelease','missing'])
def test_failures_keep_old_program_and_can_retry(remote,tmp_path,problem):
    server,client=remote
    old=tmp_path/'GateCar.exe';old.write_bytes(b'old app')
    if problem=='origin':server.release['assets'][0]['browser_download_url']='https://evil.example/GateCar.exe'
    if problem=='prerelease':server.release['prerelease']=True
    if problem=='missing':server.release['assets']=[]
    updater=Updater(tmp_path/'profile',client=client,desktop=False)
    updater.check();state=finish(updater)
    if problem in ('hash','truncated'):
        assert state['status']=='available'
        if problem=='hash':server.checksum=b'0'*64+b'  gatecar-simulator.zip\n'
        else:server.payload=server.payload[:-100]
        updater.download();state=finish(updater)
    assert state['status']=='error'
    assert old.read_bytes()==b'old app' and updater.ready is None
    assert not list(updater.cache.rglob('*.part'))


def test_cancel_download_cleans_partial_and_retry_succeeds(remote,tmp_path):
    server,client=remote
    updater=Updater(tmp_path,client=client,desktop=False)
    updater.check();finish(updater);server.slow=True
    updater.download()
    deadline=time.monotonic()+5
    while updater.status()['downloaded']==0 and time.monotonic()<deadline:time.sleep(.02)
    updater.cancel();assert finish(updater)['status']=='cancelled'
    assert not list(updater.cache.rglob('*.part')) and updater.ready is None
    server.slow=False;updater.download();assert finish(updater)['status']=='ready'


def test_cache_tampering_is_rejected_before_file_or_install(remote,tmp_path):
    server,client=remote
    updater=Updater(tmp_path,client=client,desktop=False)
    updater.check();finish(updater);updater.download();finish(updater)
    updater.file()['path'].write_bytes(b'changed')
    with pytest.raises(ValueError,match='缓存'):updater.file()


def test_network_error_is_reported_without_touching_existing_data(remote,tmp_path):
    server,client=remote
    updater=Updater(tmp_path,client=client,desktop=False)
    server.shutdown()
    server.server_close()
    updater.check();assert finish(updater)['status']=='error'
    assert not updater.cache.exists()


def test_application_http_update_download_and_origin_guard(remote,tmp_path):
    from threewheel.server import Server
    from track import Track
    server,client=remote
    with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,plugin_dir=tmp_path/'profile') as app:
        app.plugins.updater.client=client
        thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        def request(path,body=None,headers=None):
            connection=http.client.HTTPConnection('127.0.0.1',app.server_port,timeout=10)
            connection.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),
                               {'Content-Type':'application/json',**(headers or {})})
            response=connection.getresponse();raw=response.read();status=response.status;connection.close()
            return status,raw
        try:
            assert request('/api/plugin-updates/check',{})[0]==200
            finish(app.plugins.updater)
            assert request('/api/plugin-updates/download',{})[0]==200
            assert finish(app.plugins.updater)['status']=='ready'
            status,raw=request('/api/plugin-updates/file')
            assert status==200 and raw==server.payload
            assert request('/api/plugin-updates/download',{'url':'https://evil.example'})[0]==400
            assert request('/api/plugin-updates',headers={'Host':'evil.example'})[0]==403
            assert request('/api/plugin-updates/install',{},headers={'Origin':'https://evil.example'})[0]==403
            assert request('/api/plugin-updates/settings',{'auto_check':True})[0]==200
            assert app.plugins.updater.status()['auto_check']
        finally:app.shutdown();thread.join(5)


@pytest.mark.skipif(os.name!='nt',reason='Windows installer helper')
@pytest.mark.parametrize('mode',['healthy','exit','hang','parent-timeout'])
def test_windows_helper_real_replace_health_and_rollback(tmp_path,mode):
    healthy=mode=='healthy'
    from workspace_controller import find_compiler
    compiler=find_compiler()
    if not compiler:pytest.skip('C compiler unavailable')
    work=tmp_path/'path with spaces';work.mkdir()
    def build(name,release,health):
        source=work/(name+'.c');exe=work/(name+'.exe')
        source.write_text('''#include <windows.h>
#include <stdio.h>
#include <string.h>
int main(int argc,char** argv) {
 for(int i=1;i+1<argc;i++) if(strcmp(argv[i],"--update-health")==0) {
  '''+('FILE* f=fopen(argv[i+1],"wb");if(!f)return 5;fprintf(f,"{\\"ok\\":true,\\"version\\":\\"'+release+'\\"}");fclose(f);Sleep(2500);return 0;' if health=='healthy' else ('Sleep(10000);return 0;' if health=='hang' else 'return 3;'))+'''
 }
 '''+('Sleep(8000);' if health=='parent-hang' else 'Sleep(400);')+'''return 0;
}
''',encoding='utf-8')
        subprocess.run([compiler,str(source),'-mwindows','-o',str(exe)],check=True,capture_output=True)
        return exe
    old=build('old','1.3.0','parent-hang' if mode=='parent-timeout' else 'healthy')
    package=build('new','1.3.1',mode)
    target=work/'GateCar.exe';shutil.copy2(old,target)
    old_hash=digest(target);new_hash=digest(package)
    data=work/'GateCar-data';data.mkdir();(data/'user-config.json').write_text('keep me')
    parent=subprocess.Popen([str(target)],creationflags=subprocess.CREATE_NO_WINDOW)
    result=work/'result.json';marker=work/'prepared.json';health=work/'health.json'
    command=['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ROOT/'gatecar_updates/install.ps1'),
             '-Target',str(target),'-Package',str(package),'-ExpectedHash',new_hash,'-ExpectedCurrentHash',old_hash,
             '-ParentPid',str(parent.pid),'-Version','1.3.1','-DataDir',str(data),'-PreparedPath',str(marker),
             '-HealthPath',str(health),'-ResultPath',str(result),'-HealthTimeoutSeconds','5']
    if mode=='parent-timeout':command+=['-ParentWaitMilliseconds','500']
    helper=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
    stdout,stderr=helper.communicate(timeout=20)
    assert result.exists(),stdout+stderr
    recorded=json.loads(result.read_text(encoding='utf-8-sig'))
    assert recorded['status']==('installed' if healthy else 'error' if mode=='parent-timeout' else 'rolled-back'),recorded
    assert digest(target)==(new_hash if healthy else old_hash)
    assert (data/'user-config.json').read_text()=='keep me'
    assert marker.exists() and not (work/'.GateCar-update.lock').exists()
    if healthy:assert Path(recorded['backup']).is_file() and digest(recorded['backup'])==old_hash
    if mode=='parent-timeout':
        assert parent.poll() is None
        updater=Updater(work/'profile',desktop=True)
        updater.cache.mkdir(parents=True)
        shutil.copy2(result,updater.cache/'last-install.json')
        updater.state['status']='installing';updater.installer_process=helper;updater.install_token=recorded['token']
        assert updater.status()['status']=='ready'
        assert 'did not exit' in updater.status()['error']
        parent.terminate()
    parent.wait(timeout=5)


def test_prepare_cleanup_only_removes_its_own_lock_and_stage(tmp_path):
    process=subprocess.Popen([sys.executable,'-c','pass'],creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0);process.wait(timeout=5)
    target=tmp_path/'GateCar.exe';target.write_bytes(b'original')
    token='a'*32;stage=tmp_path/('.GateCar-update-'+token+'.exe');stage.write_bytes(b'stage')
    backup=tmp_path/'GateCar.exe.backup-keep';backup.write_bytes(b'backup')
    lock=tmp_path/'.GateCar-update.lock'
    lock.write_text(json.dumps(dict(pid=process.pid+1,token=token)))
    Updater._discard_preparation(process,target,token)
    assert lock.exists() and stage.exists()
    lock.write_text(json.dumps(dict(pid=process.pid,token=token)))
    Updater._discard_preparation(process,target,token)
    assert not lock.exists() and not stage.exists()
    assert target.read_bytes()==b'original' and backup.read_bytes()==b'backup'


@pytest.fixture(scope='module')
def onefile_updater(tmp_path_factory):
    pytest.importorskip('PyInstaller')
    bundle = tmp_path_factory.mktemp('frozen-updater')
    subprocess.run([
        sys.executable, '-m', 'PyInstaller', '--onefile', '--console', '--hide-console', 'hide-early',
        '--log-level', 'WARN', '--name', 'GateCar', '--distpath', str(bundle),
        '--workpath', str(bundle / 'build'), '--specpath', str(bundle), '--paths', str(ROOT),
        '--add-data', str(ROOT / 'gatecar_updates/install.ps1') + ';gatecar_updates',
        str(ROOT / 'tests/plugins/fixtures/frozen_update_probe.py'),
    ], cwd=bundle, check=True, timeout=180)
    return bundle / 'GateCar.exe'


@pytest.mark.skipif(os.name != 'nt', reason='Windows one-file installer')
@pytest.mark.parametrize('rollback', [False, True], ids=['install', 'restore'])
def test_onefile_relaunch_has_its_own_runtime(tmp_path, onefile_updater, rollback):
    data = tmp_path / 'application data'
    cache = data / 'app-updates'
    cache.mkdir(parents=True)
    target = tmp_path / 'GateCar.exe'
    shutil.copy2(onefile_updater, target)
    shutil.copy2(onefile_updater, data / 'package.exe')
    if rollback:
        (data / 'simulate-unhealthy').touch()
    subprocess.run([str(target), '--data-dir', str(data), '--prepare-test-update'], cwd=tmp_path,
                   check=True, timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)

    result_path = cache / 'last-install.json'
    old_runtime = Path((data / 'old-runtime.txt').read_text(encoding='utf-8'))
    started = data / ('rollback-runtime.txt' if rollback else 'new-runtime.txt')
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if (started.is_file() and started.stat().st_size and result_path.is_file()
                and not (tmp_path / '.GateCar-update.lock').exists() and not old_runtime.exists()):
            break
        time.sleep(.1)
    assert result_path.is_file(), 'installer did not finish'
    result = json.loads(result_path.read_text(encoding='utf-8-sig'))
    assert result['status'] == ('rolled-back' if rollback else 'installed'), result
    assert not old_runtime.exists(), 'installer kept the old temporary runtime open'
    new_runtime = Path((data / 'new-runtime.txt').read_text(encoding='utf-8'))
    assert new_runtime != old_runtime
    if rollback:
        assert Path(started.read_text(encoding='utf-8')) not in {old_runtime, new_runtime}
