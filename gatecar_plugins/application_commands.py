"""Protocol-independent application commands over replaceable V2 services."""
from copy import deepcopy
import json
import re
import threading
import time
import uuid


def update_status(updater):
    if updater is None:
        return {'status': 'disabled', 'actions': []}
    status = dict(updater.status())
    status['actions'] = [name for name in ('check', 'download', 'cancel', 'install', 'file', 'settings')
                         if callable(getattr(updater, name, None))]
    return status


class Commands:
    def __init__(self, session, scheduler, telemetry, storage, *, scope=None, market=None, updater=None):
        self.session, self.scheduler = session, scheduler
        self.telemetry, self.storage = telemetry, storage
        self.scope, self.market, self.updater = scope, market, updater
        self._storage_lock = threading.RLock()

    def _offers(self):
        return self.scope.services() if self.scope is not None else {}

    def catalog(self):
        groups = dict(engines=[], scenes=[], processors=[], controllers=[], devices=[])
        for service, offer in sorted(self._offers().items()):
            value = offer['value']
            if service.startswith('engine.'):
                group = 'engines'
                capabilities = deepcopy(getattr(getattr(value, 'create', None), 'capabilities', {}))
                name = getattr(getattr(value, 'create', None), '__name__', service)
            elif service.startswith('scene.'):
                group, capabilities = 'scenes', {}
                name = value.get('name', service) if isinstance(value, dict) else service
            elif service.startswith('sensor.device.'):
                group, capabilities = 'devices', {}
                name = value.get('name', service) if isinstance(value, dict) else service
            elif service.startswith('sensor.'):
                group, capabilities = 'processors', {}
                name = value.get('name', service) if isinstance(value, dict) else service
            elif service.startswith('controller.'):
                group, capabilities = 'controllers', {}
                name = value.get('name', service) if isinstance(value, dict) else service
            else:
                continue
            groups[group].append(dict(service=service, name=name, capabilities=capabilities,
                                      provider=offer['provider'], version=offer['version']))
        groups.update(selected=deepcopy(self.session.selection), config=deepcopy(getattr(self.session,'config',{})))
        groups['engine'] = self._engine_service()
        workbench=self._offers().get('application.workbench',{}).get('value')
        if workbench is not None:
            groups['workbench']=dict(endpoint=workbench.endpoint,features=workbench.features)
        return groups

    def _engine_service(self):
        return next((name for name, offer in self._offers().items()
                     if name.startswith('engine.') and offer['value'] is self.session.definition), None)

    def _definition(self, service):
        if not isinstance(service, str) or not service.startswith('engine.'):
            raise ValueError('Select an engine.* service')
        offer = self._offers().get(service)
        if offer is None:
            raise ValueError('Engine service unavailable: '+service)
        return offer['value']

    def track(self):
        describe = getattr(self.session, 'describe_scene', None)
        if not callable(describe):
            return {}
        return describe()

    def replays(self):
        return dict(runs=self.storage.get('replay-index', []))

    def _project(self):
        return dict(schema='gatecar.project.v1', engine=self._engine_service(),
                    config=deepcopy(getattr(self.session,'config',{})),
                    scene=deepcopy(getattr(self.session,'scene',{})), services=deepcopy(self.session.selection))

    def _persist_selection(self):
        self.storage.put('project-current', self._project())

    def _replay(self, args):
        action = args.get('action', 'save')
        if action == 'list':
            return self.replays()
        if action == 'get':
            identifier = args.get('id')
            if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{32}', identifier):
                raise ValueError('Invalid replay ID')
            replay = self.storage.get('replay-'+identifier)
            if replay is None:
                raise ValueError('Replay unavailable')
            return replay
        if action != 'save':
            raise ValueError('Unknown replay action')
        title = args.get('title', 'Simulation run')
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError('Replay title must contain 1 to 120 characters')
        capture = getattr(self.session, 'recording_snapshot', None)
        if not callable(capture):
            raise RuntimeError('Session does not support replay capture')
        recording = capture()
        identifier = uuid.uuid4().hex
        project = self._project()
        if recording.get('metadata'):
            project.update(deepcopy(recording['metadata']))
        replay = dict(id=identifier, title=title.strip(), frames=recording['frames'], result=recording['result'],
                      project=project, created_at=time.time())
        with self._storage_lock:
            index = self.storage.get('replay-index', [])
            self.storage.put('replay-'+identifier, replay)
            try:
                self.storage.put('replay-index', index+[dict(id=identifier,title=replay['title'],created_at=replay['created_at'],
                                                           frame_count=len(replay['frames']))])
            except BaseException:
                self.storage.delete('replay-'+identifier)
                raise
        return replay

    def _market(self, args):
        if self.market is None:
            raise RuntimeError('Market service unavailable')
        action = args.get('action', 'sources')
        if action == 'sources':
            if 'sources' in args:
                self.market.set_sources(args['sources'])
            return dict(sources=self.market.sources())
        if action == 'install':
            return self.market.install(args.get('path'))
        if action == 'installed':
            installed = getattr(self.market, 'installed', None)
            if not callable(installed):
                raise RuntimeError('Market does not expose installed packages')
            return dict(plugins=installed())
        raise ValueError('Unknown market action')

    def _updates(self, args):
        action = args.get('action', 'status')
        if action == 'status':
            return update_status(self.updater)
        if self.updater is None:
            raise RuntimeError('Update service unavailable')
        if action not in ('check','download','cancel','install','settings'):
            raise ValueError('Unknown update action')
        callback = getattr(self.updater, action, None)
        if not callable(callback):
            raise ValueError('当前更新服务不支持此操作')
        if action == 'settings':
            if type(args.get('auto_check')) is not bool:
                raise ValueError('auto_check 须为布尔值')
            return callback(args['auto_check'])
        return callback()

    def execute(self, command, arguments=None):
        args = {} if arguments is None else arguments
        if not isinstance(args, dict):
            raise ValueError('Command arguments must be an object')
        json.dumps(args, allow_nan=False)
        if command == 'run':
            result = self.scheduler.run(args.get('ticks',1), args.get('command'))
        elif command == 'pause':
            self.session.pause()
            result = self.session.snapshot()
        elif command == 'step':
            result = self.session.step(args.get('command'))
        elif command == 'reset':
            result = self.session.reset(args.get('config'), args.get('scene'))
            self._persist_selection()
        elif command == 'save':
            result = self.session.snapshot()
            self.storage.put(args.get('key','last-run'), result)
        elif command == 'configure':
            kwargs = {name:args[name] for name in ('config','scene') if name in args}
            if 'services' in args:
                kwargs['selection'] = args['services']
            if 'engine' in args:
                kwargs['definition'] = self._definition(args['engine'])
            result = self.session.reconfigure(**kwargs)
            self._persist_selection()
        elif command == 'load_controller':
            language = args.get('language','python')
            if language == 'python':
                source = args.get('source')
                if not isinstance(source, str) or len(source.encode('utf-8')) > 500000:
                    raise ValueError('Python source must be a string of at most 500 KB')
                config = dict(python_source=source,workspace_files=None,controller_import=None,mode='user_code')
            elif language == 'workspace':
                files = args.get('files')
                if not isinstance(files, list):
                    raise ValueError('Workspace files must be an array')
                config = dict(workspace_files=files,python_source=None,controller_import=None,mode='user_code')
            else:
                raise ValueError('Controller language must be python or workspace')
            result = self.session.reconfigure(config=config,clear_controller=True)
            self._persist_selection()
        elif command == 'catalog':
            result = self.catalog()
        elif command == 'track':
            result = self.track()
        elif command in ('replay','replays'):
            result = self._replay(args)
        elif command == 'market':
            result = self._market(args)
        elif command == 'updates':
            result = self._updates(args)
        elif command == 'project':
            key = args.get('key', 'project-current')
            if args.get('action','get') == 'save':
                result = self._project()
                self.storage.put(key, result)
            elif args.get('action','get') == 'get':
                result = self.storage.get(key)
                if result is None:
                    raise ValueError('Project unavailable')
            else:
                raise ValueError('Unknown project action')
        else:
            raise ValueError('Unknown application command: '+str(command))
        self.telemetry.publish('application.result' if command in ('catalog','track','replay','replays','market','updates','project') else 'simulation.state', result)
        return result
