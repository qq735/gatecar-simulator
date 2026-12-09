"""Discover controller source packages; execution belongs to the native adapter."""
from copy import deepcopy
from contextlib import contextmanager

from .capabilities import compatibility, validate_requirements
from .sensors import descriptor as sensor_descriptor, parameters

SCHEMA='gatecar.controller.v1'


class ControllerCompatibilityError(ValueError):pass


def descriptor(value):
    if not isinstance(value,dict) or value.get('schema')!=SCHEMA:
        raise ValueError('控制器服务需要 '+SCHEMA)
    if set(value)-{'schema','name','language','source','files','requires','parameters'}:
        raise ValueError('控制器描述符包含未知字段')
    # Share numeric parameter validation with sensor plugins, not execution code.
    sensor_descriptor(dict(schema='gatecar.sensor.processor.v1',name=value.get('name'),sensor='gyro',
                           create=lambda ctx:None,parameters=value.get('parameters',{}),requires=value.get('requires',{})))
    validate_requirements(value.get('requires',{}))
    if value.get('language')=='python':
        if not isinstance(value.get('source'),str) or len(value['source'].encode('utf-8'))>500000 or 'files' in value:
            raise ValueError('Python 控制器需要不超过 500 KB 的 source')
        compile(value['source'],'plugin-controller.py','exec')
    elif value.get('language')=='workspace':
        if not isinstance(value.get('files'),list) or 'source' in value:
            raise ValueError('C/C++ 控制器需要 files 工作区数组')
    else:raise ValueError('language 须为 python 或 workspace')
    return deepcopy(value)


class Controllers:
    def __init__(self,runtime):
        self.runtime=runtime
        self.selection=None
        self.current=None
        self.notice=''
        self._value=None
        self.suspended=False
        self._changing=False

    def _offers(self):return self.runtime.kernel.root.services('controller.')

    def _spec(self,service,model):
        offer=self._offers().get(service)
        if not offer:raise ValueError('控制器服务未启用：'+service)
        if offer['version']!='1.0.0':raise ValueError('不支持的控制器服务版本')
        spec=descriptor(offer['value'])
        caps={**self.runtime.adapter.capabilities,'active_engine':model,'magnetic':model=='front_steer'}
        raw=self.runtime.plugin_host.v2.records.get(offer['provider'])
        requires={k:v for k,v in raw[0]['requires'].items() if k!='kernel'} if raw else {}
        errors=compatibility(requires,caps)+compatibility(spec.get('requires',{}),caps)
        if errors:raise ControllerCompatibilityError('；'.join(errors))
        return offer,spec,raw[0]['version'] if raw else '1.0.0'

    def prepare(self,sim,model):
        if not self.selection or self.suspended:return None
        offer,spec,version=self._spec(self.selection['service'],model)
        params=parameters(spec,self.selection.get('parameters',{}))
        info=dict(service=self.selection['service'],provider=offer['provider'],plugin_version=version,
                  service_version=offer['version'],name=spec['name'],language=spec['language'],parameters=params)
        candidate=self.runtime.adapter.prepare_controller(sim,spec,params,model,info)
        candidate.service_value=offer['value']
        return candidate

    def commit(self,sim,candidate):
        old=self.current
        self.current=candidate
        self._value=candidate.service_value
        if old and old is not candidate:
            sim.release_plugin_controller(old)
        if candidate.replaced is not None and (not old or candidate.replaced is not old.controller):
            candidate.replaced.close()

    def select(self,sim,service,values=None,*,mode='user_code'):
        if not isinstance(service,str):raise ValueError('请选择控制器服务')
        previous=self.selection
        self.selection=dict(service=service,parameters={} if values is None else deepcopy(values))
        self._changing=True
        try:sim.reset({'mode':mode})
        except BaseException:
            self.selection=previous
            raise
        finally:self._changing=False
        self.notice='控制器已载入并复位；点击开始运行。'
        return self.describe()

    def forget(self,sim,*,stop=False):
        current=self.current
        self.selection=self.current=self._value=None
        if current:sim.release_plugin_controller(current)
        if stop:sim.stop_plugin_controller()

    @contextmanager
    def manual_import(self,sim):
        self.suspended=True
        try:
            yield
        except BaseException:raise
        else:
            self.forget(sim)
            self.notice='已切换到手动导入的控制器。'
        finally:self.suspended=False

    def reconcile(self,sim):
        if self._changing or self.suspended or not self.selection:return
        offer=self._offers().get(self.selection['service'])
        if offer and offer['value'] is self._value:return
        self._changing=True
        try:
            if offer:
                try:
                    self.select(sim,self.selection['service'],self.selection.get('parameters',{}),mode=sim.config['mode'])
                    self.notice='控制器插件已重载并复位；请重新开始。'
                    return
                except Exception as error:reason=str(error)
            else:reason='控制器提供者已停用'
            self.forget(sim,stop=True)
            self.notice=reason+'；车辆已停止，请选择控制器或运行模式。'
        finally:self._changing=False

    def prune_missing(self,sim):
        if self.selection and self.selection['service'] not in self._offers():
            self.forget(sim,stop=True)
            self.notice='控制器提供者已停用；车辆已停止，请选择控制器或运行模式。'
            return True
        return False

    def metadata(self):
        return deepcopy(self.current.info) if self.current else None

    def describe(self):
        model=self.runtime.plugin_host.provides().get('engine:capabilities',{}).get('active_engine','differential')
        rows=[]
        for service,offer in self._offers().items():
            row=dict(service=service,provider=offer['provider'],name=service,compatible=False)
            try:
                _,spec,_=self._spec(service,model)
                row.update(name=spec['name'],language=spec['language'],requires=spec.get('requires',{}),
                           parameters=spec.get('parameters',{}),compatible=True)
            except Exception as error:row['error']=str(error)
            rows.append(row)
        return dict(controllers=rows,selection=deepcopy(self.selection),current=self.metadata(),notice=self.notice)
