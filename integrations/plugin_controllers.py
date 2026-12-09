"""Build disposable native workers from controller descriptors, never call algorithms in the host."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tempfile

from gatecar_plugins.sensors import number


class NamedController:
    def __init__(self,worker,info,model,temporary=None):
        self.worker,self.info,self.model,self.temporary=worker,info,model,temporary
        self.maximum=4.
        self.closed=False

    def __getattr__(self,name):return getattr(self.worker,name)

    def reset(self,config):
        self.maximum=config.get('max_wheel_speed_m_s',config.get('motor_max_speed',4.))
        try:return self.worker.reset(config)
        except BaseException as error:self._fail(error)

    def step(self,sensors):
        try:
            result=self.worker.step(sensors)
            limits={'left_speed_m_s':(-self.maximum,self.maximum),'right_speed_m_s':(-self.maximum,self.maximum),
                    'speed_m_s':(-self.maximum,self.maximum),'steer_deg':(-35,35),'yaw_rate_deg_s':(-720,720),
                    'fan':(0,1),'left_pwm':(-10000,10000),'right_pwm':(-10000,10000)}
            for name,(lo,hi) in limits.items():
                if name in result and (not number(result[name]) or not lo<=result[name]<=hi):
                    raise ValueError('控制输出越界：'+name)
            return result
        except BaseException as error:self._fail(error)

    def _fail(self,error):
        self.close()
        if isinstance(error,KeyboardInterrupt):raise error
        raise RuntimeError(self.info['provider']+' / '+self.info['service']+': '+(str(error) or type(error).__name__)) from error

    def close(self):
        if self.closed:return
        self.closed=True
        try:self.worker.close()
        finally:
            if self.temporary is not None:self.temporary.cleanup()


@dataclass
class Prepared:
    controller: object
    info: dict
    model: str
    workspace: bool=False
    service_value: object=None
    replaced: object=None

    def close(self):self.controller.close()


def prepare(sim,spec,params,model,info):
    temporary=None
    worker=None
    workspace=spec['language']=='workspace'
    try:
        if workspace:
            from workspace_controller import compile_workspace
            files=list(spec['files'])
            if any(isinstance(f,dict) and str(f.get('path','')).lower()=='gatecar_plugin_parameters.h' for f in files):
                raise ValueError('gatecar_plugin_parameters.h 由宿主生成')
            header='\n'.join('#define GATECAR_PARAM_'+key.upper()+' ('+repr(value)+')' for key,value in sorted(params.items()))+'\n'
            files.append(dict(path='gatecar_plugin_parameters.h',text=header))
            worker,_=compile_workspace(files)
            digest=json.dumps(files,sort_keys=True,ensure_ascii=False).encode('utf-8')
        else:
            source=spec['source']+'\n\n_gatecar_plugin_reset = globals().get("reset")\n'
            source+='def reset(config):\n    config = dict(config, plugin_parameters='+repr(params)+', engine='+repr(model)+')\n'
            source+='    return _gatecar_plugin_reset(config) if callable(_gatecar_plugin_reset) else {}\n'
            digest=source.encode('utf-8')
            if model=='differential':
                from controller_worker import Controller
                worker=Controller(source)
            else:
                from app_paths import BUILD_ROOT
                from user_controller import UserController
                directory=BUILD_ROOT/'plugin_controllers';directory.mkdir(parents=True,exist_ok=True)
                temporary=tempfile.TemporaryDirectory(prefix='plugin-',dir=directory)
                path=Path(temporary.name)/'controller.py';path.write_text(source,encoding='utf-8')
                worker=UserController('python',str(path),dict(name=info['name'],language='python'))
        info={**info,'sha256':hashlib.sha256(digest).hexdigest()}
        named=NamedController(worker,info,model,temporary)
        if workspace and model=='front_steer':
            from integrations.unified import LegacyWorkspace
            named=LegacyWorkspace(sim,named)
        return Prepared(named,info,model,workspace)
    except BaseException as error:
        if worker is not None:worker.close()
        if temporary is not None:temporary.cleanup()
        if isinstance(error,KeyboardInterrupt):raise
        raise RuntimeError(info['provider']+' / '+info['service']+': '+(str(error) or type(error).__name__)) from error
