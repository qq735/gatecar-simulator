"""HTTP adapter for plugin routes; no simulator imports or native-app routing."""
import json,re,secrets,shutil,sys,threading,time,urllib.parse,zipfile
from pathlib import Path
from .plugin_progress import HEADER, stage
from .plugin_assistant import AI_PREFIX, inspect as assistant_inspect
from .scenario_plugins import API_PREFIX, MAX_DATA_BYTES, MAX_PLUGIN_BYTES, SCHEMA, normalize_import
from .plugin_extensions import inventory
from .plugin_market import PREFIX as MARKET_API, source_url, read_index, inspect_offer
from .plugin_storage import MAX_ARCHIVE_BYTES, MAX_LEGACY_REQUEST_BYTES, copy_stream, temporary_directory

HOST_API='/api/plugins/host/v1'
HOST_SCHEMA='gatecar.plugin.v1'
HOST_ACTIONS=tuple(HOST_API+'/'+action for action in ('enable','disable','reload','enable-all','disable-all'))


class PluginRequest:
    def __init__(self, handler, runtime):
        self.handler=handler
        self.server=runtime

    def __getattr__(self,name):
        return getattr(self.handler,name)

    def session(self):
        return self.server.adapter.view(self.server.adapter.native(self.handler))

    def json(self,value,status=200):
        return self.handler.json(value,status)

    def plugin_request_allowed(self):
        port = self.handler.server.server_port
        local = {f'127.0.0.1:{port}', f'localhost:{port}'}
        origin = self.headers.get('Origin')
        return (self.client_address[0] == '127.0.0.1'
                and self.headers.get('Host') in local
                and (not origin or origin in {f'http://{host}' for host in local})
                and self.headers.get('Sec-Fetch-Site') != 'cross-site')

    def do_GET(self):
        try:
            path=urllib.parse.urlsplit(self.path).path
            if path == AI_PREFIX + '/progress':
                if not self.plugin_request_allowed():return self.json(dict(error='插件接口仅限本机访问'),403)
                return self.json(self.server.transfers.snapshot(self.headers.get(HEADER)))
            if path=='/api/plugin-updates':return self.json(self.server.updater.status())
            if path=='/api/plugin-updates/file':
                ready=self.server.updater.file()
                asset=ready['path']
                self.send_response(200)
                self.send_header('Content-Type','application/octet-stream')
                self.send_header('Content-Disposition','attachment; filename="'+asset.name+'"')
                self.send_header('Content-Length',str(asset.stat().st_size))
                self.end_headers()
                with asset.open('rb') as source:copy_stream(source,self.wfile)
                return
            if path=='/api/plugin-controllers':
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    return self.json(self.server.controllers.describe())
            if path=='/api/plugin-sensors':
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    return self.json(self.server.sensors.describe())
            if path=='/api/plugin-scenes':
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    return self.json(self.server.scenes.list())
            if path=='/api/plugin-kernel':
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    return self.json(self.server.kernel.describe())
            if path=='/api/plugin-state':
                with self.server.lock:return self.json(self.session().snapshot())
            if path in ('/api/plugin-extensions','/api/plugin-panel','/api/plugin-asset'):
                if not self.plugin_request_allowed():return self.json(dict(error='插件接口仅限本机访问'),403)
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    if path=='/api/plugin-extensions':
                        return self.json(inventory(self.server.plugin_host))
                    identifier=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('id',[''])[0]
                    prefix='panel:' if path=='/api/plugin-panel' else 'vehicle:'
                    entry=self.server.plugin_host.provides().get(prefix+identifier)
                    if not isinstance(entry,dict):return self.json(dict(error='插件功能已停用'),404)
                    asset=entry['path']
                    length=asset.stat().st_size
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8' if path=='/api/plugin-panel' else 'model/gltf-binary')
                if path=='/api/plugin-panel':
                    self.send_header('Content-Security-Policy',"sandbox allow-scripts allow-downloads; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'")
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length',str(length))
                self.end_headers()
                with asset.open('rb') as stream:copy_stream(stream,self.wfile)
                return
            if path == MARKET_API:
                if not self.plugin_request_allowed():return self.json(dict(error='插件市场仅限本机访问'),403)
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    settings=self.server.market.load()
                    return self.json(dict(settings, installed=self.server.plugins.list()))
            if path == '/api/scenario-library':
                if not self.plugin_request_allowed():return self.json(dict(error='插件库仅限本机访问'),403)
                filters = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    if 'id' in filters:
                        return self.json(self.server.plugins.get(filters['id'][0]))
                    plugins=self.server.plugins.list()
                    known={item['id'] for item in plugins}
                    for row in self.server.plugin_host.list():
                        if row['id'] not in known and row.get('status')!='failed':
                            plugins.append(dict(schema=SCHEMA,id=row['id'],name=row['name'],kind='code'))
                    return self.json(dict(schema=SCHEMA,plugins=plugins,warning=self.server.plugins.warning))
            if path == '/api/scenario-editor':
                if not self.plugin_request_allowed():return self.json(dict(error='插件工具仅限本机访问'),403)
                identifier=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('id',[''])[0]
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    record=self.server.plugins.get(identifier)
                    html=record.get('editor_html')
                if not html:return self.json(dict(error='此场地没有插件编辑器'),404)
                page=html.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Security-Policy',"sandbox allow-scripts allow-downloads; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'")
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length',str(len(page)))
                self.end_headers();self.wfile.write(page);return
            if path == '/api/plugin-map-tools' or path.startswith('/plugin-map-tools/'):
                if not self.plugin_request_allowed():
                    return self.json(dict(error='插件工具仅限本机访问'),403)
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    tools = {name.removeprefix('map.tool:'): tool
                             for name, tool in self.server.plugin_host.provides().items()
                             if name.startswith('map.tool:')}
                    if path == '/api/plugin-map-tools':
                        return self.json([dict(label=label, url='/plugin-map-tools/'+urllib.parse.quote(label,safe=''))
                                          for label in tools])
                    tool = tools.get(urllib.parse.unquote(path.removeprefix('/plugin-map-tools/')))
                    if not callable(tool):
                        return self.json(dict(error='插件工具不可用'),404)
                    page = tool()
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length',str(len(page)))
                self.end_headers();self.wfile.write(page);return
            if path == HOST_API:
                if not self.plugin_request_allowed():return self.json(dict(error='插件接口仅限本机访问'),403)
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    host=self.server.plugin_host
                    return self.json(dict(schema=HOST_SCHEMA,plugins=host.list(),logs=list(host.logs),errors=host.errors,
                                          capabilities=host.provides().get('engine:capabilities',{})))
            return self.json(dict(error='Unknown plugin endpoint'),404)
        except (ValueError,TypeError) as error:return self.json(dict(error=str(error)),400)
        except Exception as error:return self.json(dict(error=str(error)),500)

    def do_POST(self):
        try:
            origin=self.headers.get('Origin');host=self.headers.get('Host','')
            if origin and origin not in [f'http://127.0.0.1:{self.handler.server.server_port}',f'http://localhost:{self.handler.server.server_port}',f'http://{host}']:
                return self.json(dict(error='不接受外部来源请求'),403)
            if self.headers.get('Sec-Fetch-Site')=='cross-site':return self.json(dict(error='不接受跨站请求'),403)
            plugin_request = self.path in {API_PREFIX+'/import', API_PREFIX+'/remove', *HOST_ACTIONS}
            assistant_request = self.path in (AI_PREFIX+'/inspect', AI_PREFIX+'/confirm', AI_PREFIX+'/package',
                                              AI_PREFIX+'/upload', AI_PREFIX+'/local', AI_PREFIX+'/discard')
            if not plugin_request and (self.path == API_PREFIX or self.path.startswith(API_PREFIX + '/')):
                return self.json(dict(error='AI API 只接受 POST /api/plugins/v1/import'),404)
            market_request = self.path.startswith(MARKET_API+'/')
            if (plugin_request or assistant_request or market_request) and not self.plugin_request_allowed():
                return self.json(dict(error='插件接口仅限本机访问'),403)
            size=int(self.headers.get('Content-Length','0'))
            if self.path == AI_PREFIX+'/upload':
                if 'Content-Length' not in self.headers:
                    return self.json(dict(error='插件上传需要 Content-Length'),411)
                if size <= 0:
                    return self.json(dict(error='请选择非空的插件 ZIP'),400)
                if self.headers.get_content_type() not in ('application/zip','application/octet-stream'):
                    return self.json(dict(error='插件上传只接收 ZIP 文件'),415)
                if MAX_ARCHIVE_BYTES and size > MAX_ARCHIVE_BYTES:
                    return self.json(dict(error='插件 ZIP 超过本机配置上限'),413)
                return self.inspect_upload(size)
            if (plugin_request or assistant_request) and MAX_PLUGIN_BYTES and size > MAX_PLUGIN_BYTES:
                return self.json(dict(error='插件请求超过大小上限'),413)
            if (plugin_request or assistant_request) and MAX_LEGACY_REQUEST_BYTES and size > MAX_LEGACY_REQUEST_BYTES:
                return self.json(dict(error='旧 JSON 导入请求过大，请使用插件市场的 ZIP 上传或本机路径入口'),413)
            if (plugin_request or assistant_request) and self.headers.get_content_type() != 'application/json':
                return self.json(dict(error='插件接口只接收 JSON'),415)
            if size < 0 or (not (plugin_request or assistant_request) and size > 3_000_000):
                return self.json(dict(error='请求大小超限'),413)
            if assistant_request and self.path != AI_PREFIX+'/package' and size > 16384:
                return self.json(dict(error='插件操作参数过大'),413)
            data=json.loads(self.rfile.read(size) or b'{}')
            if self.path.startswith('/api/plugin-updates/'):
                action=self.path.removeprefix('/api/plugin-updates/')
                if action=='settings':
                    if not isinstance(data,dict) or set(data)!={'auto_check'}:raise ValueError('更新设置无效')
                    return self.json(self.server.updater.settings(data['auto_check']))
                if data!={}:raise ValueError('更新操作不接受额外参数')
                callbacks={'check':self.server.updater.check,'download':self.server.updater.download,
                           'cancel':self.server.updater.cancel,'install':self.server.updater.install}
                if action not in callbacks:raise ValueError('未知更新操作')
                return self.json(callbacks[action]())
            if self.path in ('/api/plugin-controllers/select','/api/plugin-controllers/clear'):
                if not isinstance(data,dict):raise ValueError('控制器参数无效')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    sim=self.server.adapter.native(self.handler)
                    if self.path.endswith('/clear'):
                        if data:raise ValueError('停用控制器不接受额外参数')
                        self.server.controllers.forget(sim,stop=True)
                        return self.json(self.server.controllers.describe())
                    if set(data)-{'service','parameters'}:raise ValueError('控制器参数包含未知字段')
                    return self.json(self.server.controllers.select(sim,data.get('service'),data.get('parameters')))
            if self.path=='/api/plugin-sensors/configure':
                if not isinstance(data,dict) or set(data)!={'chain'}:raise ValueError('请输入传感器处理链')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    return self.json(self.server.sensors.configure(self.server.adapter.native(self.handler),data['chain']))
            if self.path=='/api/plugin-scenes/select':
                if not isinstance(data,dict) or set(data)!={'service'}:
                    raise ValueError('请选择场地服务')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    self.server.scenes.select(self.server.adapter.native(self.handler),data['service'])
                    return self.json(self.server.scenes.list())
            if plugin_request and size > MAX_DATA_BYTES and (not isinstance(data,dict) or 'format' not in data):
                return self.json(dict(error='标准插件 JSON 不得超过 64 KB'),413)
            if self.path in ('/api/plugin-launch','/api/plugin-unload'):
                if not isinstance(data,dict) or (self.path=='/api/plugin-launch' and not isinstance(data.get('id'),str)):
                    raise ValueError('请选择已安装的插件')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    if self.path=='/api/plugin-unload':
                        restore=getattr(self.server.adapter,'restore',None)
                        if not callable(restore):raise ValueError('当前应用不支持恢复内置场地')
                        return self.json(restore(self.server.adapter.native(self.handler)))
                    item=self.server.plugins.get(data['id'])
                    return self.json(self.server.adapter.load(self.server.adapter.native(self.handler),item))
            if self.path=='/api/plugin-command':
                if not self.plugin_request_allowed():return self.json(dict(error='插件接口仅限本机访问'),403)
                if not isinstance(data,dict) or not isinstance(data.get('id'),str):
                    raise ValueError('命令参数无效')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    command=self.server.plugin_host.provides().get('command:'+data['id'])
                    if not isinstance(command,dict):raise ValueError('插件命令不可用')
                    return self.json(command['callback'](self.session(),data.get('args')))
            if market_request:
                stage('index')
                if size > 16384 or self.headers.get_content_type() != 'application/json' or not isinstance(data,dict):
                    raise ValueError('插件市场只接收小型 JSON 请求')
                return self.market_action(self.path.removeprefix(MARKET_API+'/'), data)
            if self.path==AI_PREFIX+'/package':
                item=normalize_import(data)
                return self.confirmation(dict(id=item['id'],name=item['name'],kind=item['kind']),item)
            if self.path==AI_PREFIX+'/local':
                if not isinstance(data,dict) or set(data) != {'path'} or not isinstance(data['path'],str):
                    raise ValueError('请输入本机插件目录或 ZIP 的绝对路径')
                source = Path(data['path'])
                if not source.is_absolute() or not source.exists():
                    raise ValueError('请输入存在的本机插件目录或文件绝对路径')
                item = normalize_import(source)
                return self.confirmation(dict(id=item['id'],name=item['name'],kind=item['kind'],
                                              source_path=str(source)),item)
            if self.path==AI_PREFIX+'/discard':
                if not isinstance(data,dict) or set(data) != {'confirmation'} or not isinstance(data['confirmation'],str):
                    raise ValueError('安装确认参数无效')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    entry = self.server.assistant_reviews.pop(data['confirmation'],None)
                    if entry:self.server.release_review(entry)
                return self.json(dict(discarded=True))
            if self.path==AI_PREFIX+'/inspect':
                result, normalized_plugin = assistant_inspect(data)
                return self.confirmation(result,normalized_plugin)
            if self.path==AI_PREFIX+'/confirm':
                if not isinstance(data,dict) or set(data) != {'confirmation'} or not isinstance(data['confirmation'],str):
                    raise ValueError('请先检查插件，再确认添加')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    entry = self.server.assistant_reviews.pop(data['confirmation'],None)
                    if entry is None or entry[0] <= time.monotonic():
                        if entry:self.server.release_review(entry)
                        raise ValueError('检查确认已失效，请重新检查插件')
                try:
                    result = self.install_package(entry[1], receipt=entry[2], replace=True)
                finally:
                    self.server.release_review(entry)
                return self.json(result,201)
            if self.path==API_PREFIX+'/import':
                result = self.install_package(data)
                return self.json(result,201)
            with self.server.lock:
                if self.server.closed:raise RuntimeError('插件运行时已关闭')
                if self.path in HOST_ACTIONS:
                    host=self.server.plugin_host
                    failed=False
                    if self.path==HOST_API+'/enable-all':failed=not all(host.enable_all().values())
                    elif self.path==HOST_API+'/disable-all':host.disable_all()
                    else:
                        identifier=data.get('id') if isinstance(data,dict) else None
                        if not isinstance(identifier,str) or identifier not in {row['id'] for row in host.list()}:raise ValueError('未安装该插件')
                        if self.path==HOST_API+'/enable':failed=not host.enable(identifier)
                        elif self.path==HOST_API+'/reload':failed=not host.reload(identifier)
                        else:host.disable(identifier)
                    self.server._sync_plugin_formats()
                    if failed:
                        target=None if self.path==HOST_API+'/enable-all' else identifier
                        errors=[row['id']+'：'+row['error'] for row in host.list() if row.get('error') and (target is None or row['id']==target)]
                        return self.json(dict(schema=HOST_SCHEMA,plugins=host.list(),error='；'.join(errors) or '插件启用失败'),409)
                    return self.json(dict(schema=HOST_SCHEMA,plugins=host.list()))
                if self.path==API_PREFIX+'/remove':
                    identifier = data.get('id') if isinstance(data,dict) else None
                    if not isinstance(identifier,str) or not identifier:raise ValueError('未安装该插件')
                    guard=getattr(self.server.plugin_host,'guard_id',None)
                    if callable(guard):guard(identifier)
                    try:record=self.server.plugins.remove(identifier)
                    except ValueError:
                        directory=self.server.plugins.plugin_root/identifier
                        if identifier not in {row['id'] for row in self.server.plugin_host.list()} or not directory.is_dir():raise
                        self.server.plugin_host.disable(identifier)
                        self.server._sync_plugin_formats()
                        try:shutil.rmtree(directory)
                        except FileNotFoundError:pass
                        except OSError as exc:raise ValueError(f'无法删除插件目录：{exc}') from exc
                        self.server.plugin_host.rescan()
                        self.server._sync_plugin_formats()
                        return self.json(dict(removed=identifier,plugins=self.server.plugins.list()))
                    if record.get('kind')=='code':
                        self.server.plugin_host.disable(identifier)
                        self.server._sync_plugin_formats()
                        directory=self.server.plugins.plugin_root/identifier
                        try:shutil.rmtree(directory)
                        except FileNotFoundError:pass
                        except OSError as exc:raise ValueError(f'无法删除插件目录：{exc}') from exc
                        self.server.plugins.forget(identifier)
                        self.server.plugin_host.rescan()
                    self.server._sync_plugin_formats()
                    return self.json(dict(removed=identifier,plugins=self.server.plugins.list()))
            return self.json(dict(error='Unknown plugin endpoint'),404)
        except (ValueError,TypeError,RuntimeError,zipfile.BadZipFile) as error:
            return self.json(dict(error=str(error)),400)
        except Exception as error:
            return self.json(dict(error=str(error)),500)

    def install_package(self, data, *, receipt=None, replace=False):
        item = normalize_import(data)
        try:
            # All large copies happen here, while other simulation requests run.
            with self.server.plugins.prepare(item) as package:
                stage('commit')
                with self.server.lock:
                    if self.server.closed:raise RuntimeError('插件运行时已关闭')
                    if self.server.closed:raise RuntimeError('插件运行时已关闭，安装已取消')
                    identifier = package['id']
                    guard=getattr(self.server.plugin_host,'guard_id',None)
                    if callable(guard):guard(identifier)
                    previous = self.server.plugins.installed.get(identifier)
                    enabled = any(row['id']==identifier and row['enabled'] for row in self.server.plugin_host.list())
                    settings = self.server.market.load()
                    if receipt:settings['receipts'][identifier]=receipt
                    else:settings['receipts'].pop(identifier,None)
                    replacing = replace and previous and (previous != package or previous['kind']=='code')
                    if replacing:
                        if previous['kind']=='code':
                            self.server.plugin_host.disable(identifier)
                            self.server._sync_plugin_formats()
                    try:
                        with self.server.market.transaction(settings) as commit:
                            if replacing:
                                result = self.server.plugins.replace(package,on_commit=commit)
                            else:
                                result = self.server.plugins.install(package,allow_identical=replace,on_commit=commit)
                    except Exception:
                        self.server.plugin_host.rescan()
                        if replacing and enabled:self.server.plugin_host.enable(identifier)
                        self.server._sync_plugin_formats()
                        raise
                    if result['kind']=='code':self.server.plugin_host.rescan()
                    self.server._sync_plugin_formats()
                    return result
        finally:
            if item is not data:self.server.release_review((0,item,None))

    def inspect_upload(self, size):
        if not self.server.install_slots.acquire(blocking=False):
            return self.json(dict(error='已有插件包正在检查，请稍后重试'),429)
        previous_timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(60)
            with temporary_directory(prefix='gatecar-upload-') as temporary:
                source = Path(temporary) / 'plugin.zip'
                with source.open('wb') as output:
                    copy_stream(self.rfile,output,maximum=MAX_ARCHIVE_BYTES,expected=size,progress=stage('upload',size))
                item = normalize_import(source)
            return self.confirmation(dict(id=item['id'],name=item['name'],kind=item['kind']),item)
        finally:
            self.connection.settimeout(previous_timeout)
            self.server.install_slots.release()

    def confirmation(self, result, plugin, receipt=None):
        with self.server.lock:
            if self.server.closed:
                self.server.release_review((0,plugin,None))
                raise RuntimeError('插件运行时已关闭，检查已取消')
            now=time.monotonic()
            pending=self.server.assistant_reviews
            for key in [key for key, entry in pending.items() if entry[0]<=now]:
                self.server.release_review(pending.pop(key))
            if len(pending)>=8:
                self.server.release_review(pending.pop(next(iter(pending))))
            token=secrets.token_urlsafe(24)
            pending[token]=(now+300,plugin,receipt)
        return self.json(dict(result,confirmation=token))

    def market_action(self, action, data):
        if action=='favorite':
            url=source_url(data.get('url'))
            identifier=data.get('id')
            selected=data.get('selected')
            if not isinstance(identifier,str) or not re.fullmatch(r'[a-z][a-z0-9-]{2,47}',identifier) or type(selected) is not bool:
                raise ValueError('收藏参数无效')
            with self.server.lock:
                if self.server.closed:raise RuntimeError('插件运行时已关闭')
                settings=self.server.market.load()
                favorites=settings.setdefault('favorites',[])
                favorites=[entry for entry in favorites if entry!={'url':url,'id':identifier}]
                if selected:
                    if len(favorites)>=1000:raise ValueError('收藏数量已达上限')
                    favorites.append(dict(url=url,id=identifier))
                settings['favorites']=favorites
                self.server.market.save(settings)
            return self.json(dict(favorites=favorites))
        if action in ('add','remove'):
            url=source_url(data.get('url'))
            index=read_index(url) if action=='add' else None
            with self.server.lock:
                if self.server.closed:raise RuntimeError('插件运行时已关闭')
                settings=self.server.market.load()
                sources=[item for item in settings['sources'] if item['url']!=url]
                if index is not None:
                    if len(sources)>=16:raise ValueError('最多添加 16 个索引')
                    sources.append(dict(url=url,title=index['title']))
                settings['sources']=sources
                self.server.market.save(settings)
            return self.json(settings)
        if action=='updates':
            with self.server.lock:
                if self.server.closed:raise RuntimeError('插件运行时已关闭')
                settings=self.server.market.load()
                installed=dict(self.server.plugins.installed)
            offers=[];errors=[]
            for source in settings['sources']:
                try:
                    index=read_index(source['url'])
                    for entry in index['plugins']:
                        identifier=entry['id']
                        if identifier not in installed:continue
                        receipt=settings['receipts'].get(identifier)
                        if receipt and receipt.get('index_url')!=source['url']:continue
                        current=receipt.get('version') if receipt else installed[identifier].get('plugin',{}).get('version')
                        if not current:continue
                        compatible=next((version for version in entry['versions'] if version['compatible']),None)
                        if compatible and tuple(map(int,compatible['version'].split('.')))>tuple(map(int,current.split('.'))):
                            offers.append(dict(compatible,id=identifier,name=entry['name'],kind=entry['kind'],url=source['url'],current=current))
                except (ValueError,OSError) as error:
                    errors.append(dict(url=source['url'],error=str(error)))
            return self.json(dict(updates=offers,errors=errors))
        if action not in ('browse','inspect','reinstall'):
            return self.json(dict(error='未知插件市场操作'),404)
        identifier=data.get('id')
        if action=='reinstall':
            if not isinstance(identifier,str):raise ValueError('请选择要重装的插件')
            with self.server.lock:
                if self.server.closed:raise RuntimeError('插件运行时已关闭')
                offer=self.server.market.load()['receipts'].get(identifier)
            if offer is None:raise ValueError('没有可重装的固定版本记录')
        else:
            url=source_url(data.get('url'))
            with self.server.lock:
                if self.server.closed:raise RuntimeError('插件运行时已关闭')
                known=any(row['url']==url for row in self.server.market.load()['sources'])
            if not known:raise ValueError('请先添加索引')
            index=read_index(url)
            if action=='browse':return self.json(index)
            entry=next((row for row in index['plugins'] if row['id']==identifier),None)
            version=next((row for row in entry['versions'] if row['version']==data.get('version')),None) if entry else None
            if version is None:raise ValueError('索引中找不到该版本')
            if version['commit']!=data.get('commit'):raise ValueError('索引版本已变更，请刷新后重试')
            offer=dict(version,id=entry['id'],kind=entry['kind'],index_url=url)
        installed=None
        if action=='inspect' and offer['kind']=='code' and not data.get('full'):
            with self.server.lock:
                current=self.server.plugins.installed.get(identifier)
                if current and current.get('kind')=='code':
                    installed=self.server.plugins.plugin_root/identifier
        item=inspect_offer(offer,installed)
        details=dict(offer,name=item['name'])
        if hasattr(item,'transfer'):details['transfer']=item.transfer
        return self.confirmation(details,item,offer)
