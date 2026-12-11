"""Fixed-repository releases, cancellable verified downloads and desktop handoff."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from urllib.request import Request, HTTPRedirectHandler, build_opener
from urllib.parse import urlsplit
import uuid

from gatecar_version import VERSION

REPOSITORY='qq735/gatecar-simulator'
API='https://api.github.com/repos/'+REPOSITORY+'/releases/latest'
VERSION_RE=re.compile(r'v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)')
MAX_ASSET=1024**3


def health_path(value, cache, app_data_root):
    """Accept this updater's marker or the v1.3 installer handoff directory."""
    from gatecar_plugins.paths import profile_root
    path=Path(value).resolve()
    roots=(Path(cache).resolve(),(profile_root('unified',app_data_root)/'app-updates').resolve())
    if not any(path.is_relative_to(root) for root in roots):
        raise ValueError('Invalid update health path')
    return path


def version(value):
    if not isinstance(value,str) or not VERSION_RE.fullmatch(value):raise ValueError('正式版本需要 vX.Y.Z')
    return tuple(map(int,VERSION_RE.fullmatch(value).groups()))


class Cancelled(Exception):pass


class Redirects(HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,message,headers,newurl):
        parsed=urlsplit(newurl)
        if parsed.scheme!='https' or parsed.hostname not in {
                'github.com','api.github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}:
            raise ValueError('更新下载重定向到了非 GitHub 地址')
        return super().redirect_request(request,fp,code,message,headers,newurl)


class Client:
    def __init__(self):self.opener=build_opener(Redirects())

    def open(self,url):
        return self.opener.open(Request(url,headers={'User-Agent':'GateCar/'+VERSION,
            'Accept':'application/vnd.github+json' if url==API else 'application/octet-stream',
            'X-GitHub-Api-Version':'2022-11-28'}),timeout=15)

    def read(self,url,limit):
        with self.open(url) as response:
            body=response.read(limit+1)
        if len(body)>limit:raise ValueError('更新信息超过大小限制')
        return body


def digest(path):
    result=hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):result.update(chunk)
    return result.hexdigest()


class Updater:
    def __init__(self,data_root,*,client=None,current=VERSION,desktop=None,app_data_root=None):
        from app_paths import DATA_ROOT
        self.root=Path(data_root).resolve()
        self.application_data_root=Path(app_data_root or DATA_ROOT).resolve()
        self.cache=self.root/'app-updates'
        self.client=client or Client()
        self.current=current
        self.desktop=(getattr(sys,'frozen',False) and os.name=='nt') if desktop is None else desktop
        self.request_exit=None
        self.lock=threading.RLock()
        self.cancelled=threading.Event()
        self.thread=None
        self.closed=False
        self.offer=None
        self.ready=None
        self.installer_process=None
        self.install_token=None
        self.install_target=None
        try:
            settings=json.loads((self.root/'app-update-settings.json').read_text(encoding='utf-8'))
            self.auto_check=settings.get('auto_check') is True
        except (OSError,ValueError,AttributeError):self.auto_check=False
        self.state=dict(status='idle',current_version=current,latest_version=None,notes='',release_url='',
                        downloaded=0,total=0,error='',message='')

    def status(self):
        with self.lock:
            try:
                raw=(self.cache/'last-install.json').read_bytes()
                last_install=json.loads(raw.decode('utf-8-sig')) if len(raw)<=16384 else None
            except (OSError,ValueError):last_install=None
            if self.state['status']=='installing' and self.installer_process is not None and self.installer_process.poll() is not None:
                if self.install_target is not None:self._discard_preparation(self.installer_process,self.install_target,self.install_token)
                message=last_install.get('message') if isinstance(last_install,dict) and last_install.get('token')==self.install_token else '安装助手已退出，当前程序保持运行'
                self.state.update(status='ready',error=message,message='安装未完成，可重试；当前程序仍在运行')
                self.installer_process=None
            return {**deepcopy(self.state),'can_download':self.offer is not None,
                    'auto_check':self.auto_check,'package':'GateCar.exe' if self.desktop else 'gatecar-simulator.zip',
                    'can_install':bool(self.desktop and callable(self.request_exit)),'file_ready':bool(self.ready),'last_install':last_install}

    def settings(self,auto_check):
        if type(auto_check) is not bool:raise ValueError('auto_check 须为布尔值')
        with self.lock:
            self.root.mkdir(parents=True,exist_ok=True)
            temporary=self.root/('update-settings-'+uuid.uuid4().hex+'.tmp')
            try:
                temporary.write_text(json.dumps(dict(auto_check=auto_check)),encoding='utf-8')
                os.replace(temporary,self.root/'app-update-settings.json')
            finally:temporary.unlink(missing_ok=True)
            self.auto_check=auto_check
            return self.status()

    def _start(self,status,callback):
        with self.lock:
            if self.closed:raise RuntimeError('更新服务已关闭')
            if self.state['status']=='installing' or (self.thread and self.thread.is_alive()):
                raise ValueError('更新操作正在进行，请等待或取消')
            self.cancelled.clear()
            retry_action='download' if status=='downloading' else 'check'
            self.state.update(status=status,error='',message='',downloaded=0,total=0,retry_action=None)
            def run():
                try:callback()
                except Cancelled:
                    with self.lock:self.state.update(status='cancelled',message='更新操作已取消',error='',retry_action=retry_action)
                except Exception as error:
                    with self.lock:self.state.update(status='error',error=str(error) or type(error).__name__,retry_action=retry_action)
            self.thread=threading.Thread(target=run,daemon=True,name='gatecar-app-update')
            self.thread.start()
            return self.status()

    def check(self):return self._start('checking',self._check)

    def _check(self):
        raw=json.loads(self.client.read(API,1024*1024).decode('utf-8-sig'))
        self._cancel()
        if not isinstance(raw,dict) or raw.get('draft') or raw.get('prerelease'):raise ValueError('更新源不是正式发布版本')
        tag=raw.get('tag_name');remote=version(tag)
        html='https://github.com/'+REPOSITORY+'/releases/tag/'+tag
        if raw.get('html_url')!=html:raise ValueError('更新版本来源不匹配')
        if not isinstance(raw.get('body',''),str):raise ValueError('更新说明格式无效')
        offer=None
        if remote>version(self.current):
            filename='GateCar.exe' if self.desktop else 'gatecar-simulator.zip'
            checksum='GateCar.exe.sha256' if self.desktop else 'gatecar-simulator.sha256'
            assets=raw.get('assets',[])
            if not isinstance(assets,list):raise ValueError('更新附件格式无效')
            selected={}
            for name in (filename,checksum):
                matches=[a for a in assets if isinstance(a,dict) and a.get('name')==name]
                if len(matches)!=1:raise ValueError('正式版本缺少唯一附件：'+name)
                asset=matches[0]
                expected='https://github.com/'+REPOSITORY+'/releases/download/'+tag+'/'+name
                if asset.get('browser_download_url')!=expected or asset.get('state','uploaded')!='uploaded':
                    raise ValueError('更新附件来源或状态无效')
                if type(asset.get('size')) is not int or not 0<asset['size']<=(MAX_ASSET if name==filename else 4096):
                    raise ValueError('更新附件大小无效')
                selected[name]=dict(url=expected,size=asset['size'],digest=asset.get('digest'))
            offer=dict(version=tag.lstrip('v'),filename=filename,asset=selected[filename],checksum=selected[checksum])
        with self.lock:
            self._cancel()
            self.offer=offer
            self.ready=None
            self.state.update(status='available' if offer else 'current',latest_version=tag.lstrip('v'),
                              release_url=html,notes=raw.get('body',''),message='' if offer else '当前已是最新正式版本')

    def _cancel(self):
        if self.cancelled.is_set() or self.closed:raise Cancelled()

    def cancel(self):
        with self.lock:
            if self.state['status']=='installing':raise ValueError('安装已开始，不能取消')
            self.cancelled.set()
            if self.thread and self.thread.is_alive():self.state['message']='正在取消，等待当前网络读取结束…'
            return self.status()

    def download(self):
        with self.lock:
            if not self.offer:raise ValueError('请先检查可用更新')
            offer=deepcopy(self.offer)
        return self._start('downloading',lambda:self._download(offer))

    def _download(self,offer):
        checksum=self.client.read(offer['checksum']['url'],4096).decode('utf-8-sig').strip()
        match=re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?'+re.escape(offer['filename']),checksum)
        if not match:raise ValueError('更新校验文件格式或文件名无效')
        expected=match[1].lower()
        if offer['asset']['digest'] and offer['asset']['digest']!='sha256:'+expected:
            raise ValueError('GitHub 附件摘要与校验文件不一致')
        self._cancel()
        self.cache.mkdir(parents=True,exist_ok=True)
        directory=(self.cache/offer['version']).resolve()
        if not directory.is_relative_to(self.cache.resolve()):raise ValueError('更新缓存路径无效')
        directory.mkdir(exist_ok=True)
        partial=directory/(offer['filename']+'.'+uuid.uuid4().hex+'.part')
        target=directory/offer['filename']
        count=0;result=hashlib.sha256()
        with self.lock:self.state.update(total=offer['asset']['size'])
        try:
            with self.client.open(offer['asset']['url']) as response,partial.open('xb') as output:
                while True:
                    self._cancel()
                    chunk=response.read(256*1024)
                    self._cancel()
                    if not chunk:break
                    count+=len(chunk)
                    if count>offer['asset']['size'] or count>MAX_ASSET:raise ValueError('更新附件大小与发布信息不符')
                    result.update(chunk);output.write(chunk)
                    with self.lock:self.state['downloaded']=count
            if count!=offer['asset']['size'] or result.hexdigest()!=expected:raise ValueError('更新文件不完整或 SHA-256 校验失败')
            with partial.open('rb') as source:magic=source.read(4)
            if not (magic[:2]==b'MZ' if self.desktop else magic[:2]==b'PK'):raise ValueError('更新文件格式不正确')
            with self.lock:
                self._cancel()
                os.replace(partial,target)
                self.ready=dict(path=target,sha256=expected,version=offer['version'])
                self.state.update(status='ready',message='下载及校验完成')
        finally:partial.unlink(missing_ok=True)

    def file(self):
        with self.lock:
            if not self.ready or self.state['status']!='ready':raise ValueError('尚无已校验的更新文件')
            ready=dict(self.ready)
        if not ready['path'].is_file() or digest(ready['path'])!=ready['sha256']:
            raise ValueError('更新缓存已变化，请重新下载')
        return ready

    def install(self):
        if not self.desktop or os.name!='nt' or not getattr(sys,'frozen',False) or not callable(self.request_exit):
            raise ValueError('当前为源码运行，请下载源码包并按升级说明操作')
        ready=self.file()
        with self.lock:
            if self.thread and self.thread.is_alive():raise ValueError('请等待下载任务结束')
            self.state.update(status='installing',error='',message='正在准备退出并安装')
        try:
            self._launch_installer(ready)
        except Exception as error:
            with self.lock:self.state.update(status='ready',error=str(error),message='安装准备失败，当前程序保持运行')
            raise
        timer=threading.Timer(.75,self._exit_for_install);timer.daemon=True;timer.start()
        return self.status()

    def _exit_for_install(self):
        if self.status()['status']!='installing':return
        try:self.request_exit()
        except Exception as error:
            process=self.installer_process
            if process is not None:
                if process.poll() is None:process.terminate();process.wait(timeout=5)
                if self.install_target is not None:self._discard_preparation(process,self.install_target,self.install_token)
                self.installer_process=None
            with self.lock:self.state.update(status='ready',error=str(error),message='退出未完成，请重试')

    def _launch_installer(self,ready):
        token=uuid.uuid4().hex
        prepared=self.cache/(token+'.prepared.json')
        health=self.cache/(token+'.health.json')
        result=self.cache/'last-install.json'
        target=Path(sys.executable).resolve()
        command=['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(Path(__file__).with_name('install.ps1')),
                 '-Target',str(target),'-Package',str(ready['path']),'-ExpectedHash',ready['sha256'],
                 '-ExpectedCurrentHash',digest(target),'-ParentPid',str(os.getpid()),'-Version',ready['version'],
                 '-DataDir',str(self.application_data_root),'-PreparedPath',str(prepared),'-HealthPath',str(health),'-ResultPath',str(result),'-InstallToken',token]
        startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        # The helper outlives the old one-file process and starts the replacement
        # (or backup) at the very same EXE path. Give that restart a new runtime.
        # PowerShell has loaded install.ps1 by the time it signals 'prepared'.
        process=subprocess.Popen(
            command, startupinfo=startup,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            cwd=target.parent, env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'},
        )
        with self.lock:self.installer_process=process;self.install_token=token;self.install_target=target
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            if process.poll() is not None:
                self._discard_preparation(process,target,token)
                raise RuntimeError('安装助手准备失败，请查看 app-updates/last-install.json')
            if prepared.is_file():return
            time.sleep(.1)
        process.terminate();process.wait(timeout=5)
        self._discard_preparation(process,target,token)
        with self.lock:self.installer_process=None
        raise RuntimeError('安装助手准备超时，当前程序未退出')

    @staticmethod
    def _discard_preparation(process,target,token):
        # Only after our child has exited, and only for its matching lock token.
        # Never remove another updater's lock or an EXE backup.
        if process.poll() is None:return
        lock=target.parent/'.GateCar-update.lock'
        try:
            owner=json.loads(lock.read_text(encoding='utf-8-sig'))
            if owner.get('pid')!=process.pid or owner.get('token')!=token:return
            lock.unlink()
            (target.parent/('.GateCar-update-'+token+'.exe')).unlink(missing_ok=True)
        except (OSError,ValueError,AttributeError):pass

    def close(self):
        self.closed=True;self.cancelled.set()
        if self.thread and self.thread.is_alive():self.thread.join(timeout=1)
