"""A small, instance-scoped seam between apps and the plugin implementation."""
import json
import mimetypes
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlsplit

from .http import PluginRequest
from .plugin_progress import HEADER, Transfers
from .plugin_extensions import apply as apply_filters
from .plugin_host import PluginHost
from .plugin_market import MarketSettings
from .scenario_plugins import PluginLibrary, TRACK_FORMAT, FORMATS, format_scope, register_format
from .plugin_storage import copy_stream
from .capabilities import compatibility
from gatecar_kernel import Kernel
from .v2 import PluginHosts
from .scenes import Scenes
from .sensors import Sensors
from .controllers import Controllers
from gatecar_updates import Updater

WEB = Path(__file__).resolve().parent / 'web'
ASSETS = {'/plugins/' + path.name: path for path in WEB.iterdir() if path.is_file()}


class PluginRuntime:
    def __init__(self, adapter, data_root, lock=None, *, providers=None):
        self.adapter = adapter
        adapter.runtime = self
        self.data_root = Path(data_root).resolve()
        self.lock = lock if lock is not None else threading.RLock()
        self.plugins = PluginLibrary(self.data_root/'plugins-v1.json', self.data_root/'plugins')
        self.market = MarketSettings(self.data_root/'market-v1.json')
        self.formats = {TRACK_FORMAT: dict(FORMATS[TRACK_FORMAT])}
        self.transfers = Transfers()
        self.assistant_reviews = {}
        self.cleanup_pending = {}
        self.install_slots = threading.BoundedSemaphore(2)
        self.closed = False
        self._plugin_formats = {}
        self._scene_recovery = False
        self._reset_depth=0
        self._host_pending=False
        self._host_reconciling=False
        self.kernel = Kernel(providers=providers)
        with format_scope(self.formats):
            legacy = PluginHost(self.plugins.plugin_root, capabilities={
                'app': adapter, 'engine:capabilities': dict(adapter.capabilities)})
            try:
                self.plugin_host = PluginHosts(legacy, self.kernel)
            except Exception:
                self.kernel.close()
                legacy.close()
                raise
            self._sync_plugin_formats()
        self.scenes = Scenes(self)
        self.sensors = Sensors(self)
        self.controllers = Controllers(self)
        self.updater = Updater(self.data_root)
        self.plugin_host.on_change = self._host_changed

    def _host_changed(self):
        if self.closed:return
        self._host_pending=True
        if self._reset_depth or self._host_reconciling:return
        get_sim = getattr(self.adapter, 'get_sim', None)
        if callable(get_sim):
            self._host_reconciling=True
            try:
                for _ in range(4):
                    if not self._host_pending:break
                    self._host_pending=False
                    sim=get_sim(None)
                    controller_removed=self.controllers.prune_missing(sim)
                    self.sensors.prune_missing()
                    self.controllers.reconcile(sim)
                    self.scenes.reconcile(sim)
                    self.sensors.reconcile(sim)
                    if controller_removed:sim.stop_plugin_controller()
                if self._host_pending:self.plugin_host._record('lifecycle','插件状态未收敛，请检查复位回调')
            finally:self._host_reconciling=False

    def scene_metadata(self):
        from copy import deepcopy
        selected=deepcopy(self.scenes.selected)
        if selected:
            record=self.plugin_host.v2.records.get(selected['provider'])
            selected['plugin_version']=record[0]['version'] if record else None
        return selected

    def handle(self, handler, method):
        path = urlsplit(handler.path).path
        if method == 'GET' and path in ASSETS:
            asset = ASSETS[path]
            handler.send_response(200)
            handler.send_header('Content-Type', mimetypes.guess_type(asset.name)[0] or 'application/octet-stream')
            handler.send_header('Content-Length', str(asset.stat().st_size))
            handler.send_header('Cache-Control', 'no-store')
            handler.end_headers()
            with asset.open('rb') as source:copy_stream(source,handler.wfile)
            return True
        if not path.startswith(('/api/plugin-', '/api/plugins/', '/api/scenario-', '/plugin-map-tools/')):
            return False
        request = PluginRequest(handler,self)
        if not request.plugin_request_allowed():
            request.json({'error':'插件功能仅限本机同源访问'},403)
            return True
        with format_scope(self.formats):
            if self.closed:request.json({'error':'插件运行时已关闭'},503)
            elif method == 'GET':request.do_GET()
            else:
                with self.transfers.track(handler.headers.get(HEADER)) as accepted:
                    if accepted:
                        request.do_POST()
                    else:
                        request.json({'error':'插件传输标识无效或正在使用'}, 409)
        return True

    def has_filter(self, stage):
        if self._scene_recovery:return False
        return any(key.startswith('filter:'+stage+':') for key in self.plugin_host.provides())

    def apply(self, stage, sim, value):
        if self.closed or not self.has_filter(stage):return value
        with format_scope(self.formats):
            capabilities={**self.plugin_host.provides().get('engine:capabilities',{})}
            if hasattr(sim,'drive_model'):
                model=getattr(sim,'_reset_model',sim.drive_model)
                capabilities.update(active_engine=model,magnetic=model=='front_steer')
            def eligible(name):
                entry=self.plugin_host._entries.get(name.rsplit(':',1)[-1])
                return not entry or (not entry['error'] and not compatibility(entry['raw'].get('requires',{}),capabilities))
            return apply_filters(self.plugin_host,stage,self.adapter.view(sim),value,eligible)

    def emit(self, event, sim, *args):
        if not self.closed and not self._scene_recovery:
            with format_scope(self.formats):
                capabilities=dict(self.plugin_host.provides().get('engine:capabilities',{}))
                if hasattr(sim,'drive_model'):
                    model=getattr(sim,'_reset_model',sim.drive_model)
                    capabilities.update(active_engine=model,magnetic=model=='front_steer')
                def eligible(plugin_id):
                    entry=self.plugin_host._entries.get(plugin_id)
                    return not entry or (not entry['error'] and not compatibility(entry['raw'].get('requires',{}),capabilities))
                self.plugin_host.emit_filtered(event,eligible,self.adapter.view(sim),*args)

    def _sync_plugin_formats(self):
        desired = {key.split(':',1)[1]:value for key,value in self.plugin_host.provides().items()
                   if key.startswith('course.format:') and callable(value)}
        prepared={key:value for key,value in self.formats.items() if key not in self._plugin_formats}
        accepted={}
        with format_scope(prepared):
            for key,value in desired.items():
                try:
                    register_format(key,value)
                    accepted[key]=value
                except ValueError as error:self.plugin_host._record('course.format:'+key,str(error))
        self.formats.clear();self.formats.update(prepared)
        self._plugin_formats = accepted

    def release_review(self, entry):
        package=entry[1]
        close=getattr(package,'close',None)
        if not close:return
        try:
            close()
            self.cleanup_pending.pop(id(package),None)
        except Exception as error:
            if id(package) not in self.cleanup_pending:
                print(f'[gatecar] 插件暂存清理稍后重试：{error}',file=sys.stderr)
            self.cleanup_pending[id(package)]=package

    def expire(self):
        with self.lock:
            now=time.monotonic()
            for token,entry in list(self.assistant_reviews.items()):
                if entry[0]<=now:self.release_review(self.assistant_reviews.pop(token))
            for package in list(self.cleanup_pending.values()):self.release_review((0,package,None))

    def close(self):
        with self.lock:
            if self.closed:return
            self.updater.close()
            if self.controllers.current:self.controllers.current.close()
            self.sensors.session.close()
            with format_scope(self.formats):
                self.plugin_host.close()
                self._sync_plugin_formats()
            self.closed=True
            for entry in self.assistant_reviews.values():self.release_review(entry)
            self.assistant_reviews.clear()
            for package in list(self.cleanup_pending.values()):self.release_review((0,package,None))
