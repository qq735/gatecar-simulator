"""Explicit V2 assembly for headless execution. No plugin installation or HTTP."""
import importlib.util
import json
from pathlib import Path
import sys
import uuid

from gatecar_kernel import Kernel, Plugin, Service, Dependency
from gatecar_kernel.contracts import satisfies, VERSION
from .v2 import validate_manifest
from .session import Session, BatchScheduler


def package_plugin(directory, engine_service=None):
    directory = Path(directory).resolve()
    raw = validate_manifest(json.loads((directory/'gatecar-plugin.json').read_text(encoding='utf-8-sig')), directory)
    if not satisfies(VERSION, raw['requires'].get('kernel','>=2.0.0')):
        raise ValueError('Unsupported plugin kernel requirement')
    # Engine compatibility is evaluated by business consumers, not a bootstrap
    # adapter claiming a hardcoded list of installed vehicle types.
    requirements = {k:v for k,v in raw['requires'].items() if k != 'kernel'}
    needs_engine = bool(requirements.get('engines') or requirements.get('capabilities'))
    if needs_engine and engine_service is None: raise ValueError('Package requires an engine selection')

    def setup(ctx):
        from .capabilities import compatibility
        caps = {}
        if needs_engine:
            definition = ctx.require(engine_service)
            caps = dict(getattr(definition.create,'capabilities',{}))
            caps.update(active_engine=caps.get('engine'),magnetic='magnetic' in caps.get('sensors',[]))
        reasons = compatibility(requirements,caps)
        if reasons: raise ValueError('; '.join(reasons))
        module_name = 'gatecar_assembly_'+uuid.uuid4().hex
        spec = importlib.util.spec_from_file_location(module_name, directory/raw['entry'])
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        ctx.cleanup(lambda: sys.modules.pop(module_name, None))
        exec(compile((directory/raw['entry']).read_bytes(), str(directory/raw['entry']), 'exec'), module.__dict__)
        return module.setup(ctx)

    dependencies = [Dependency(**s) for s in raw['inject']]
    if needs_engine and not any(d.name==engine_service for d in dependencies): dependencies.append(Dependency(engine_service))
    return Plugin(raw['id'], setup, raw['version'],
                  tuple(Service(**s) for s in raw['provides']),
                  tuple(dependencies))


class Application:
    def __init__(self, config, base_dir):
        if not isinstance(config, dict) or config.get('schema') != 'gatecar.application.v1':
            raise ValueError('Expected gatecar.application.v1')
        if set(config)-{'schema','plugins','providers','engine','session','run','builtins','parameters'}:
            raise ValueError('Unknown application configuration fields')
        session = config.get('session', {})
        run = config.get('run', {})
        if not isinstance(session, dict) or set(session)-{'dt_s','config','scene','services','execution'}:
            raise ValueError('Invalid session configuration')
        if not isinstance(run, dict) or set(run)-{'ticks','command'}:
            raise ValueError('Invalid batch configuration')
        ticks = run.get('ticks', 1)
        if type(ticks) is not int or ticks < 0:
            raise ValueError('ticks must be a nonnegative integer')
        paths = config.get('plugins')
        if not isinstance(paths, list) or not paths or any(not isinstance(p, str) for p in paths):
            raise ValueError('plugins must list package directories')
        engine = config.get('engine')
        if not isinstance(engine, str) or not engine.startswith('engine.'):
            raise ValueError('Select an engine.* service')
        self.kernel = Kernel(providers=config.get('providers'))
        self.run_config = run
        try:
            plugins = [package_plugin(Path(base_dir)/p,engine) for p in paths]
            from .builtin_services import plugins as official_services
            plugins += official_services(config.get('builtins',[]),config.get('parameters',{}),base_dir,self.kernel.root)
            if len({p.id for p in plugins}) != len(plugins):
                raise ValueError('Duplicate plugin IDs')
            for plugin in plugins:
                self.kernel.root.register(plugin)
            # These default services are ordinary providers. Configuration can
            # select alternative packages publishing the same contracts.
            def setup_session(ctx):
                from .execution import ExecutionChain
                offers = {}
                for name in dependencies:
                    candidates = [p for p in plugins if any(s.name == name for s in p.provides)]
                    chosen = config.get('providers',{}).get(name)
                    candidate = next((p for p in candidates if p.id == chosen),None) if chosen else (candidates[0] if len(candidates)==1 else None)
                    offers[name] = dict(provider=candidate.id if candidate else name,
                        plugin_version=candidate.version if candidate else '1.0.0',
                        version=next((s.version for s in candidate.provides if s.name==name),'1.0.0') if candidate else '1.0.0',
                        value=ctx.require(name))
                class BoundServices:
                    closed = False
                    def services(inner,prefix=''):
                        return {k:v for k,v in offers.items() if k.startswith(prefix)}
                class HookScope:
                    closed = False
                    def services(inner, prefix=''):
                        chosen = set(session.get('execution',[]))
                        return {k:v for k,v in offers.items() if k.startswith(prefix) and k in chosen}
                chain = ExecutionChain(HookScope())
                ctx.cleanup(chain.close)
                value = Session(ctx.require(engine), dt_s=session.get('dt_s', .005),execution=chain,scope=BoundServices(),selection=session.get('services'))
                ctx.cleanup(value.close)
                value.reset(session.get('config'), session.get('scene'))
                ctx.provide('simulation.session', value)
            def setup_scheduler(ctx):
                value = BatchScheduler(ctx.require('simulation.session'))
                ctx.cleanup(value.close)
                ctx.provide('simulation.scheduler', value)
            selected = session.get('services',{})
            if not isinstance(selected,dict) or set(selected)-{'scene','processors','controller','devices'}: raise ValueError('Invalid session service selection')
            dependencies = {engine, *session.get('execution',[])}
            # Loaded business offers may be selected later by the UI without
            # changing references underneath a running cycle. Their lifecycle
            # remains a declared dependency of this session.
            dependencies.update(s.name for p in plugins for s in p.provides
                if s.name.startswith(('engine.','scene.','sensor.','controller.')) or s.name=='legacy.host')
            if selected.get('scene'): dependencies.add(selected['scene'])
            for item in selected.get('processors',[])+selected.get('devices',[]): dependencies.add(item['service'])
            if selected.get('controller'): dependencies.add(selected['controller']['service'])
            defaults = [
                Plugin('gatecar.session', setup_session, provides=(Service('simulation.session'),), inject=tuple(Dependency(n) for n in sorted(dependencies))),
                Plugin('gatecar.batch', setup_scheduler, provides=(Service('simulation.scheduler'),), inject=(Dependency('simulation.session'),)),
            ]
            reserved = {p.id for p in defaults}
            if any(p.id in reserved for p in plugins):
                raise ValueError('Package uses a reserved default plugin ID')
            providers = config.get('providers') or {}
            defaults = [p for p in defaults if providers.get(p.provides[0].name, p.id) == p.id]
            for plugin in defaults:
                self.kernel.root.register(plugin)
            self.kernel.root.enable(*(p.id for p in plugins+defaults))
        except BaseException:
            self.kernel.close()
            raise

    def run(self):
        return self.kernel.root.get('simulation.scheduler').run(
            self.run_config.get('ticks', 1), self.run_config.get('command'))

    def close(self):
        self.kernel.close()
        if self.kernel.describe()['pending_cleanup']:
            raise RuntimeError('Application resources remain pending cleanup; call close() to retry')

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def load(path):
    path = Path(path).resolve()
    return Application(json.loads(path.read_text(encoding='utf-8-sig')), path.parent)


def main():
    import argparse
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'): stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Run a configured V2 headless application')
    parser.add_argument('config', type=Path)
    parser.add_argument('--serve', action='store_true', help='Keep configured transport hosts alive')
    args = parser.parse_args()
    with load(args.config) as app:
        if args.serve:
            try: app.kernel.root.get('application.host').run()
            except KeyboardInterrupt: pass
        else:
            print(json.dumps(app.run(), ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
