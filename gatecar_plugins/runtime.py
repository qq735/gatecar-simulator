"""A small, instance-scoped seam between apps and the plugin implementation."""
import json
import mimetypes
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlsplit

from .http import PluginRequest
from .plugin_extensions import apply as apply_filters
from .plugin_host import PluginHost
from .plugin_market import MarketSettings
from .scenario_plugins import PluginLibrary, TRACK_FORMAT, FORMATS, format_scope, register_format, unregister_format
from .plugin_storage import copy_stream

WEB = Path(__file__).resolve().parent / 'web'
ASSETS = {'/plugins/' + path.name: path for path in WEB.iterdir() if path.is_file()}


class PluginRuntime:
    def __init__(self, adapter, data_root, lock=None):
        self.adapter = adapter
        adapter.runtime = self
        self.data_root = Path(data_root).resolve()
        self.lock = lock if lock is not None else threading.RLock()
        self.plugins = PluginLibrary(self.data_root/'plugins-v1.json', self.data_root/'plugins')
        self.market = MarketSettings(self.data_root/'market-v1.json')
        self.formats = {TRACK_FORMAT: dict(FORMATS[TRACK_FORMAT])}
        self.assistant_reviews = {}
        self.cleanup_pending = {}
        self.install_slots = threading.BoundedSemaphore(2)
        self.closed = False
        self._plugin_formats = {}
        with format_scope(self.formats):
            self.plugin_host = PluginHost(self.plugins.plugin_root, capabilities={
                'app': adapter, 'engine:capabilities': dict(adapter.capabilities)})
            self._sync_plugin_formats()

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
            else:request.do_POST()
        return True

    def has_filter(self, stage):
        return any(key.startswith('filter:'+stage+':') for key in self.plugin_host.provides())

    def apply(self, stage, sim, value):
        if self.closed or not self.has_filter(stage):return value
        with format_scope(self.formats):
            return apply_filters(self.plugin_host,stage,self.adapter.view(sim),value)

    def emit(self, event, sim, *args):
        if not self.closed:
            with format_scope(self.formats):
                self.plugin_host.emit(event,self.adapter.view(sim),*args)

    def _sync_plugin_formats(self):
        desired = {key.split(':',1)[1]:value for key,value in self.plugin_host.provides().items()
                   if key.startswith('course.format:') and callable(value)}
        with format_scope(self.formats):
            for key in set(self._plugin_formats)-set(desired):unregister_format(key)
            for key,value in desired.items():
                if self._plugin_formats.get(key) is not value:register_format(key,value)
        self._plugin_formats = desired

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
            with format_scope(self.formats):
                self.plugin_host.close()
                self._sync_plugin_formats()
            self.closed=True
            for entry in self.assistant_reviews.values():self.release_review(entry)
            self.assistant_reviews.clear()
            for package in list(self.cleanup_pending.values()):self.release_review((0,package,None))
