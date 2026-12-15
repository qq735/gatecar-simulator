"""Official service providers selected by application configuration."""
from pathlib import Path
from gatecar_kernel import Plugin, Service, Dependency


def plugins(names, parameters, base_dir, scope):
    result = []
    def data_path(value):
        if value.startswith('$DATA/'):
            from app_paths import BUILD_ROOT
            return BUILD_ROOT/value[6:]
        return Path(base_dir)/value
    def add(identifier, service, factory, dependencies=()):
        if identifier not in names: return
        services = (service,) if isinstance(service,str) else service
        def setup(ctx):
            value = factory(ctx, parameters.get(identifier, {}))
            close = getattr(value, 'close', None)
            if close: ctx.cleanup(close)
            for name in services: ctx.provide(name, value)
        result.append(Plugin(identifier, setup, provides=tuple(Service(name) for name in services),
                             inject=tuple(Dependency(*d) if isinstance(d, tuple) else Dependency(d) for d in dependencies)))
    def file_store(ctx, p):
        from .services import FileStore
        return FileStore(data_path(p.get('root','$DATA/documents')))
    def memory(ctx, p):
        from .services import MemoryStore
        return MemoryStore()
    def telemetry(ctx, p):
        from .services import Telemetry
        return Telemetry(p.get('capacity',256))
    def commands(ctx, p):
        from .application_commands import Commands
        class Catalog:
            def __init__(self): self.offers = {}
            def services(self,prefix=''):
                values = scope.try_services()
                if values is not None: self.offers = values
                return {k:v for k,v in self.offers.items() if k.startswith(prefix)}
        return Commands(*(ctx.require(n) for n in ('simulation.session','simulation.scheduler','application.telemetry','storage.documents')),
                        scope=Catalog(),market=ctx.require('distribution.market'),updater=ctx.require('application.updates'))
    def http(ctx, p):
        from .transport import HTTPHost
        host = HTTPHost(ctx.require('application.commands'),ctx.require('application.telemetry'),ctx.require('simulation.session'),
                        port=p.get('port',0),ui=ctx.require('ui.host'))
        ui = ctx.require('ui.host')
        if ui:
            try:
                host._revokers.append(host.routes.register('GET','/api/ui',lambda _:ui.catalog()))
                host._revokers.append(host.routes.register('GET','/',lambda _:('text/html; charset=utf-8',ui.shell())))
                sdk = Path(__file__).parent/'web/v2-ui.js'
                host._revokers.append(host.routes.register('GET','/ui/v2-ui.js',lambda _:('text/javascript',sdk.read_bytes())))
            except BaseException:
                host.close(); raise
        return host
    def ui(ctx, p):
        from .ui import UIHost
        return UIHost(scope,legacy=ctx.require('legacy.host'))
    def market(ctx, p):
        return Distribution(ctx.require('storage.documents'),data_path(p.get('root','$DATA/plugin-profile')),reserved_ids=scope.kernel.root.specs)
    def updates(ctx, p):
        from gatecar_updates import Updater
        return Updater(data_path(p.get('root','$DATA/updates')))
    def realtime(ctx,p):
        from .session import BatchScheduler
        return BatchScheduler(ctx.require('simulation.session'),realtime=True)
    def recordings(ctx,p):
        from threewheel.replay_store import ReplayStore
        return ReplayStore(data_path(p.get('root','$DATA/replays')))
    def workbench(ctx,p):
        from .workbench import Workbench
        return Workbench(ctx.require('application.commands'),ctx.require('legacy.host'),
            ctx.require('storage.replays'),ctx.require('transport.http'),scope,
            ctx.require('simulation.session'),ctx.require('simulation.scheduler'),
            ctx.require('application.updates'),ctx.require('distribution.market'),port=p.get('port',0),
            running_poll_ms=p.get('running_poll_ms',200))
    def legacy(ctx,p):
        from .legacy_service import LegacyService
        return LegacyService(data_path(p.get('root','$DATA/plugin-profile'))/'plugins')
    add('storage.file','storage.documents',file_store)
    add('storage.memory','storage.documents',memory)
    add('application.telemetry','application.telemetry',telemetry)
    add('application.commands','application.commands',commands,
        ('simulation.session','simulation.scheduler','application.telemetry','storage.documents',
         ('distribution.market','>=1.0.0',True),('application.updates','>=1.0.0',True)))
    add('scheduler.realtime','simulation.scheduler',realtime,('simulation.session',))
    add('storage.replays','storage.replays',recordings)
    add('legacy.host','legacy.host',legacy)
    add('ui.host','ui.host',ui,(('legacy.host','>=1.0.0',True),))
    add('transport.http','transport.http',http,
        ('application.commands','application.telemetry','simulation.session',('ui.host','>=1.0.0',True)))
    add('distribution.local','distribution.market',market,('storage.documents',))
    add('updates.github','application.updates',updates)
    add('application.workbench','application.workbench',workbench,
        ('application.commands','legacy.host','storage.replays','transport.http',
         'simulation.session','simulation.scheduler',('application.updates','>=1.0.0',True),
         ('distribution.market','>=1.0.0',True)))
    add('host.browser',('host.browser','application.host'),lambda ctx,p: Browser(ctx.require('transport.http'),p),('transport.http',))
    add('host.desktop',('host.desktop','application.host'),lambda ctx,p: Desktop(ctx.require('transport.http'),p,ctx.require('application.updates')),
        ('transport.http',('application.updates','>=1.0.0',True)))
    unknown = set(names)-{p.id for p in result}
    if unknown: raise ValueError('Unknown builtin services: '+', '.join(sorted(unknown)))
    return result


class Distribution:
    """Local installer policy; alternate sources/policies publish this service."""
    def __init__(self, storage, root, *, reserved_ids=()):
        import threading
        from .scenario_plugins import PluginLibrary
        from .plugin_market import MarketSettings
        self.storage, self.root = storage, root
        self._lock=threading.RLock()
        self._reserved_ids=frozenset(reserved_ids)
        self._workbench_state={}
        self._library=PluginLibrary(self.root/'plugins-v1.json',self.root/'plugins')
        self._settings=MarketSettings(self.root/'market-v1.json')
        if not self._settings.path.exists():
            previous=self.storage.get('market-sources',None)
            if previous is not None:
                settings=self._settings.load();settings['sources']=previous;self._settings.save(settings)
    def workbench_resources(self):
        """Optional full-market protocol, sharing one package index and lock."""
        return dict(library=self._library,settings=self._settings,lock=self._lock,installed_state=self._workbench_state)
    def sources(self):
        with self._lock:
            return self._settings.load()['sources']
    def set_sources(self, sources):
        if not isinstance(sources,list): raise ValueError('sources must be an array')
        with self._lock:
            settings=self._settings.load();settings['sources']=sources;self._settings.save(settings)
    def install(self, path):
        from .scenario_plugins import normalize_import
        item=normalize_import(Path(path))
        try:
            if item['id'] in self._reserved_ids:
                raise ValueError('Plugin belongs to application configuration; change configuration and restart: '+item['id'])
            with self._lock:return self._library.install(item)
        finally:
            close=getattr(item,'close',None)
            if callable(close):close()
    def installed(self):
        with self._lock:return self._library.list()
    def close(self): pass


class Desktop:
    def __init__(self, transport, parameters, updater=None):
        self.transport = transport
        self.title = parameters.get('title','GateCar')
        self.window = None
        self.updater = updater
    def run(self, startup=None):
        import webview
        self.window = webview.create_window(self.title,self.transport.endpoint,width=1280,height=900)
        if self.updater is not None: self.updater.request_exit = self.window.destroy
        webview.start(startup) if startup is not None else webview.start()
    def close(self):
        if self.updater is not None: self.updater.request_exit = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class Browser:
    def __init__(self, transport, parameters):
        import threading
        self.transport = transport
        self.open_browser = parameters.get('open',False)
        self._stop = threading.Event()
    def run(self):
        print(self.transport.endpoint,flush=True)
        if self.open_browser:
            import webbrowser
            webbrowser.open(self.transport.endpoint)
        self._stop.wait()
    def close(self):
        self._stop.set()
