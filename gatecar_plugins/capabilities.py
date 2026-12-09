"""Declarative compatibility checks, performed before importing plugin code."""
ENGINES = frozenset({'differential', 'front_steer'})


def validate_requirements(requires):
    if not isinstance(requires, dict):
        raise ValueError('requires 应为对象')
    if set(requires)-{'host','engines','capabilities'}:raise ValueError('requires 包含未知字段')
    engines = requires.get('engines', [])
    import re
    if not isinstance(engines, list) or any(not isinstance(x, str) or not re.fullmatch(r'[a-z][a-z0-9_.-]{0,95}', x) for x in engines):
        raise ValueError('requires.engines 应为车型标识列表')
    capabilities = requires.get('capabilities', [])
    if not isinstance(capabilities, list) or any(not isinstance(x, str) or not x for x in capabilities):
        raise ValueError('requires.capabilities 应为非空能力名称列表')


def compatibility(requires, capabilities):
    validate_requirements(requires)
    reasons = []
    if requires.get('host'):
        from .plugin_host import HOST_VERSION,_version_satisfies
        if not _version_satisfies(HOST_VERSION,requires['host']):
            reasons.append(f"需要本体 {requires['host']}，当前 {HOST_VERSION}")
    engines = requires.get('engines', [])
    active = capabilities.get('active_engine')
    if engines and active not in engines:
        reasons.append('适用车型：' + '、'.join(engines))
    for name in requires.get('capabilities', []):
        if capabilities.get(name) is not True:
            reasons.append('缺少能力：' + name)
    return reasons
