"""Ordered, session-owned sensor processors; no simulator imports."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import inspect
import math
import random
import re

from .capabilities import compatibility, validate_requirements

SCHEMA = 'gatecar.sensor.processor.v1'
SAMPLE = 'gatecar.sensor.sample.v1'
UNITS = {'camera': 'gray8', 'gyro': 'deg/s'}


class SensorError(RuntimeError):
    pass


def sync(value):
    if inspect.isawaitable(value):
        if inspect.iscoroutine(value):value.close()
        raise ValueError('传感器处理器必须同步执行')
    return value


def number(value):
    return type(value) in (int,float) and math.isfinite(value)


def descriptor(value):
    if not isinstance(value,dict) or value.get('schema') != SCHEMA:
        raise ValueError('传感器服务需要 '+SCHEMA)
    if set(value)-{'schema','name','sensor','parameters','requires','create'}:
        raise ValueError('传感器描述符包含未知字段')
    if not isinstance(value.get('name'),str) or not 1<=len(value['name'].strip())<=60:
        raise ValueError('传感器处理器名称须为 1–60 字符')
    if value.get('sensor') not in UNITS or not callable(value.get('create')):
        raise ValueError('处理器需要 camera/gyro 和 create(context)')
    validate_requirements(value.get('requires',{}))
    fields=value.get('parameters',{})
    if not isinstance(fields,dict):raise ValueError('parameters 须为参数定义对象')
    for key,field in fields.items():
        if not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',key):
            raise ValueError('无效参数名称')
        if not isinstance(field,dict) or set(field)!={'type','min','max','default'} or field['type'] not in ('number','integer'):
            raise ValueError('参数需要 type/min/max/default')
        if not all(number(field[k]) for k in ('min','max','default')) or not field['min']<=field['default']<=field['max']:
            raise ValueError('参数范围或默认值无效：'+key)
        if field['type']=='integer' and type(field['default']) is not int:
            raise ValueError('整数参数默认值须为整数：'+key)
    return value


def parameters(spec, values):
    if not isinstance(values,dict) or set(values)-set(spec.get('parameters',{})):
        raise ValueError('参数包含未知字段')
    result={}
    for key,field in spec.get('parameters',{}).items():
        value=values.get(key,field['default'])
        if not number(value) or not field['min']<=value<=field['max'] or (field['type']=='integer' and type(value) is not int):
            raise ValueError('参数超出范围：'+key)
        result[key]=value
    return result


def validate_sample(packet, sensor, engine, now):
    if not isinstance(packet,dict) or set(packet)!={'schema','sensor','engine','unit','sample_id','sampled_at_s','delivered_at_s','valid','value'}:
        raise ValueError('采样包字段不完整或含未知字段')
    if (packet['schema'],packet['sensor'],packet['engine'],packet['unit'])!=(SAMPLE,sensor,engine,UNITS[sensor]):
        raise ValueError('采样包来源或单位不匹配')
    if type(packet['sample_id']) is not int or packet['sample_id']<0 or type(packet['valid']) is not bool:
        raise ValueError('采样编号或有效状态无效')
    if not all(number(packet[k]) for k in ('sampled_at_s','delivered_at_s')) or not 0<=packet['sampled_at_s']<=packet['delivered_at_s']<=now+1e-8:
        raise ValueError('采样/交付时间无效或来自未来')
    value=packet['value']
    if sensor=='gyro':
        if not number(value):raise ValueError('陀螺仪须为有限 deg/s')
    else:
        if not isinstance(value,dict) or set(value)!={'width','height','pixels','line_valid','line_error','gap_hint'}:
            raise ValueError('相机数据字段不完整')
        w,h=value['width'],value['height']
        if (w,h) not in ((80,60),(188,120)) or type(w) is not int or type(h) is not int:
            raise ValueError('相机尺寸须为 80×60 或 188×120')
        pixels=value['pixels']
        if not isinstance(pixels,list) or len(pixels)!=w*h or any(type(x) is not int or not 0<=x<=255 for x in pixels):
            raise ValueError('相机 pixels 须为尺寸匹配的 gray8 数组')
        if type(value['line_valid']) is not bool or type(value['gap_hint']) is not bool or not number(value['line_error']):
            raise ValueError('相机有效状态或视觉误差无效')
    return packet


@dataclass
class ProcessorContext:
    parameters: dict
    seed: int
    engine: str
    sensor: str
    rng: random.Random


class SensorSession:
    def __init__(self, engine, seed):
        self.engine,self.seed=engine,seed
        self.stages=[]
        self.latest={}
        self.failure=''
        self.closed=False
        self.clocks={}
        self.fresh={}

    def active(self,sensor):
        return not self.closed and any(row['sensor']==sensor for row in self.stages)

    def process(self,sensor,packet,now):
        if self.failure:raise SensorError(self.failure)
        if self.closed:raise SensorError('传感器会话已释放')
        self.clocks[sensor]=now
        for row in self.stages:
            if row['sensor']!=sensor:continue
            try:
                if packet is not None:
                    validate_sample(packet,sensor,self.engine,now)
                    row['sources'][packet['sample_id']] = (packet['sampled_at_s'],
                        (packet['value']['width'],packet['value']['height']) if sensor=='camera' else None)
                    if len(row['sources'])>4096:row['sources'].pop(next(iter(row['sources'])))
                packet=sync(row['processor'].process(deepcopy(packet),now))
                if packet is not None:
                    validate_sample(packet,sensor,self.engine,now)
                    source=row['sources'].get(packet['sample_id'])
                    shape=(packet['value']['width'],packet['value']['height']) if sensor=='camera' else None
                    if source!=(packet['sampled_at_s'],shape):
                        raise ValueError('处理器改变了采样来源、时间或相机尺寸，或延迟超过 4096 个输入采样')
                    if packet['sample_id']<=row['last_id'] or packet['sampled_at_s']<row['last_sampled']:
                        raise ValueError('处理器交付了重复或倒序采样')
                    row['sources']={key:value for key,value in row['sources'].items() if key>packet['sample_id']}
                    row.update(last_id=packet['sample_id'],last_sampled=packet['sampled_at_s'],
                               delivered=row['delivered']+1,delay_s=now-packet['sampled_at_s'])
                    packet['delivered_at_s']=now
            except BaseException as error:
                if isinstance(error,KeyboardInterrupt):raise
                self.failure=f"{row['provider']} / {row['service']} / {sensor}: {str(error) or type(error).__name__}"
                raise SensorError(self.failure) from error
        if packet is not None:
            self.latest[sensor]=deepcopy(packet)
        self.fresh[sensor]=bool(packet is not None and packet['valid'])
        return packet

    def samples(self):
        return {key:{**{k:v for k,v in packet.items() if k!='value'},
                     'fresh':self.fresh.get(key,False),'age_s':max(0.,self.clocks.get(key,packet['delivered_at_s'])-packet['sampled_at_s'])}
                for key,packet in self.latest.items()}

    def metadata(self):
        return [dict(service=r['service'],provider=r['provider'],plugin_version=r['plugin_version'],
                     service_version=r['service_version'],sensor=r['sensor'],parameters=deepcopy(r['parameters']),seed=str(r['seed']))
                for r in self.stages]

    def describe(self):
        return dict(engine=self.engine,seed=self.seed,chain=self.metadata(),error=self.failure,
                    stages=[dict(service=r['service'],sensor=r['sensor'],delivered=r['delivered'],delay_s=r['delay_s']) for r in self.stages],
                    latest=self.samples())

    def close(self):
        if self.closed:return
        self.closed=True
        for row in reversed(self.stages):
            close=getattr(row['processor'],'close',None)
            if callable(close):
                try:sync(close())
                except BaseException as error:
                    if isinstance(error,KeyboardInterrupt):raise
                    self.failure=self.failure or '传感器资源清理失败：'+(str(error) or type(error).__name__)
        self.stages.clear();self.latest.clear()


class Sensors:
    def __init__(self,runtime):
        self.runtime=runtime
        self.selection=[]
        self.session=SensorSession('differential',7)
        self.notice=''
        self._reconciling=False
        self._values={}
        self._dirty=False

    def _offers(self):return self.runtime.kernel.root.services('sensor.')

    def _spec(self,service,engine):
        offer=self._offers().get(service)
        if offer is None:raise ValueError('传感器服务未启用：'+service)
        if offer['version']!='1.0.0':raise ValueError('不支持的传感器服务版本')
        spec=descriptor(offer['value'])
        caps={**self.runtime.adapter.capabilities,'active_engine':engine,'magnetic':engine=='front_steer'}
        raw=self.runtime.plugin_host.v2.records.get(offer['provider'])
        requires={k:v for k,v in raw[0]['requires'].items() if k!='kernel'} if raw else {}
        errors=compatibility(requires,caps)+compatibility(spec.get('requires',{}),caps)
        if errors:raise ValueError('；'.join(errors))
        return offer,spec,raw[0]['version'] if raw else '1.0.0'

    def prepare(self,engine,seed):
        session=SensorSession(engine,seed)
        try:
            for choice in self.selection:
                offer,spec,version=self._spec(choice['service'],engine)
                params=parameters(spec,choice.get('parameters',{}))
                derived=int.from_bytes(hashlib.sha256(f"{seed}:{choice['service']}".encode()).digest()[:8],'big')
                context=ProcessorContext(deepcopy(params),derived,engine,spec['sensor'],random.Random(derived))
                try:processor=sync(spec['create'](context))
                except BaseException as error:
                    if isinstance(error,KeyboardInterrupt):raise
                    raise SensorError(f"{offer['provider']} / {choice['service']} / {spec['sensor']} create: {str(error) or type(error).__name__}") from error
                row=dict(service=choice['service'],provider=offer['provider'],plugin_version=version,
                         service_version=offer['version'],sensor=spec['sensor'],parameters=params,seed=derived,
                         processor=processor,last_id=-1,last_sampled=-1.,delivered=0,delay_s=0.,sources={})
                session.stages.append(row)
                if not callable(getattr(processor,'process',None)):
                    raise ValueError('处理器实例需要 process(packet, now_s)')
            return session
        except BaseException:
            session.close()
            raise

    def commit(self,session):
        old=self.session
        self.session=session
        self._values={key:self._offers()[key]['value'] for key in {c['service'] for c in self.selection} if key in self._offers()}
        old.close()
        self._dirty=False

    def configure(self,sim,chain):
        if not isinstance(chain,list) or len(chain)>16:raise ValueError('处理链须为最多 16 项的数组')
        if any(not isinstance(c,dict) or set(c)-{'service','parameters'} or not isinstance(c.get('service'),str) for c in chain):
            raise ValueError('处理链需要 service 和 parameters')
        if len({c['service'] for c in chain})!=len(chain):raise ValueError('同一处理器不能重复添加')
        previous=self.selection
        self.selection=deepcopy(chain)
        self._reconciling=True
        try:sim.reset({'mode':'demo'})
        except BaseException:
            self.selection=previous
            raise
        finally:self._reconciling=False
        self.notice='已应用传感器处理链并复位；请重新选择控制模式。'
        return self.describe()

    def reconcile(self,sim):
        if self._reconciling or (not self.selection and not self._dirty):return
        offers=self._offers()
        if not self._dirty and all(c['service'] in offers and offers[c['service']]['value'] is self._values.get(c['service']) for c in self.selection):return
        self._reconciling=True
        try:
            self.selection=[c for c in self.selection if c['service'] in offers]
            self.session.close()
            try:
                sim.reset({'mode':'demo'})
                self.notice='传感器插件已变更，处理链已重建并复位。'
            except Exception as error:
                sim.stop()
                self.notice='传感器处理链重建失败，仿真已停止：'+str(error)
        finally:self._reconciling=False

    def prune_missing(self):
        offers=self._offers()
        remaining=[c for c in self.selection if c['service'] in offers]
        if len(remaining)!=len(self.selection):
            self.selection=remaining
            self.session.close()
            self._dirty=True

    def describe(self):
        engine=self.runtime.plugin_host.provides().get('engine:capabilities',{}).get('active_engine','differential')
        rows=[]
        for service,offer in self._offers().items():
            row=dict(service=service,provider=offer['provider'],name=service,compatible=False)
            try:
                _,spec,_=self._spec(service,engine)
                row.update(name=spec['name'],sensor=spec['sensor'],parameters=deepcopy(spec.get('parameters',{})),compatible=True)
            except Exception as error:row['error']=str(error)
            rows.append(row)
        return dict(processors=rows,selection=deepcopy(self.selection),notice=self.notice,**self.session.describe())
