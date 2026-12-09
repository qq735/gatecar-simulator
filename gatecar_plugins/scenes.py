"""Pure scene documents and host-side selection; geometry belongs to the adapter."""
from copy import deepcopy
import json

from .capabilities import compatibility, validate_requirements

SCHEMA = 'gatecar.scene.v1'


def document(value):
    if not isinstance(value, dict) or value.get('schema') != SCHEMA:
        raise ValueError('场地服务需要 '+SCHEMA)
    if set(value)-{'schema','name','data','requires','optional_capabilities'}:
        raise ValueError('场地文档包含未知字段')
    if not isinstance(value.get('name'), str) or not 1 <= len(value['name'].strip()) <= 60:
        raise ValueError('场地名称须为 1–60 字符')
    if not isinstance(value.get('data'), dict):
        raise ValueError('场地 data 须为对象')
    requires = value.get('requires', {})
    validate_requirements(requires)
    optional = value.get('optional_capabilities', [])
    if not isinstance(optional, list) or any(not isinstance(x,str) or not x for x in optional):
        raise ValueError('optional_capabilities 须为能力名称数组')
    try:
        result = json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (ValueError, TypeError, OverflowError) as error:
        raise ValueError('场地必须是有限数值的 JSON 数据') from error
    result.update(name=value['name'].strip(), requires=deepcopy(requires), optional_capabilities=optional[:])
    return result


class Scenes:
    def __init__(self, runtime):
        self.runtime = runtime
        self.selected = None
        self.notice = ''
        self._value = None
        self._optional = ()
        self._reconciling = False

    def _offers(self):
        return self.runtime.kernel.root.services('scene.')

    def _capabilities(self, model=None):
        caps = dict(self.runtime.plugin_host.provides().get('engine:capabilities', {}))
        if model is not None:
            caps.update(active_engine=model, magnetic=model=='front_steer')
        return caps

    def _prepare(self, service, model=None):
        offer = self._offers().get(service)
        if offer is None:
            raise ValueError('场地服务未启用：'+service)
        if offer['version'] != '1.0.0':
            raise ValueError('不支持的场地服务版本：'+offer['version'])
        scene = document(offer['value'])
        caps = self._capabilities(model)
        raw = self.runtime.plugin_host.v2.records.get(offer['provider'])
        requirements = {k:v for k,v in raw[0]['requires'].items() if k != 'kernel'} if raw else {}
        reasons = compatibility(requirements, caps)+compatibility(scene['requires'], caps)
        if reasons:
            raise ValueError('；'.join(reasons))
        prepare = getattr(self.runtime.adapter, 'prepare_scene', None)
        if not callable(prepare):
            raise ValueError('当前应用不支持 V2 场地服务')
        track = prepare(scene['data'])
        warnings = ['可选能力未提供：'+key for key in scene['optional_capabilities'] if caps.get(key) is not True]
        return offer, scene, track, warnings

    def check_model(self, model):
        if self.selected:
            self._prepare(self.selected['service'], model)

    def list(self):
        rows = []
        for service, offer in self._offers().items():
            row = dict(service=service, provider=offer['provider'], name=service, compatible=False,
                       selected=bool(self.selected and self.selected['service']==service))
            try:
                _, scene, _, warnings = self._prepare(service)
                row.update(name=scene['name'], requires=scene['requires'], warnings=warnings, compatible=True)
            except Exception as error:
                row['error'] = str(error) or type(error).__name__
            rows.append(row)
        return dict(scenes=rows, selected=deepcopy(self.selected), notice=self.notice)

    def select(self, sim, service):
        if not isinstance(service, str):
            raise ValueError('请选择场地服务')
        offer, scene, track, warnings = self._prepare(service)
        # Selection commits after both native geometry and simulator reset succeed.
        result = sim.load_scene(scene['data'], service)
        self.selected = dict(service=service, provider=offer['provider'], name=scene['name'], warnings=warnings)
        self._value = offer['value']
        self._optional = tuple(scene['optional_capabilities'])
        self.notice = ''
        return result

    def forget(self):
        self.selected = self._value = None
        self._optional = ()
        self.notice = ''

    def reconcile(self, sim):
        if not self.selected or self._reconciling or self.runtime.closed:
            return
        offer = self._offers().get(self.selected['service'])
        if offer and offer['provider']==self.selected['provider'] and offer['value'] is self._value:
            caps = self._capabilities()
            self.selected['warnings'] = ['可选能力未提供：'+key for key in self._optional if caps.get(key) is not True]
            return
        self._reconciling = True
        try:
            if offer:
                try:
                    self.select(sim, self.selected['service'])
                    return
                except Exception:
                    pass
            # Recovery bypasses V1 filters for this reset so a broken plugin cannot
            # prevent restoring the native built-in course after provider removal.
            self.runtime._scene_recovery = True
            try:
                try:
                    sim.clear_plugin()
                except Exception as error:
                    # The provider is already gone. Retain only inert geometry,
                    # stop motion and drop the dead service selection.
                    sim.stop()
                    self.forget()
                    self.notice = '恢复内置场地失败，仿真已停止，请恢复内置场地重试：'+(str(error) or type(error).__name__)
                    self.runtime.plugin_host._record('scene-recovery',self.notice)
                    return
            finally:
                self.runtime._scene_recovery = False
            self.forget()
            self.notice = '场地插件已停用或重载失败，已恢复内置场地。'
        finally:
            self._reconciling = False
