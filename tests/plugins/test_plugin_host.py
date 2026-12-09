import json
import shutil
import textwrap
from pathlib import Path

import pytest

import native_core
from gatecar_plugins.plugin_host import HOST_VERSION, PluginHost


def plugins_root(tmp_path):
    root = tmp_path / 'plugins'
    root.mkdir()
    return root


def make_plugin(root, plugin_id, source, *, manifest=None, dirname=None):
    directory = root / (dirname or plugin_id)
    directory.mkdir(parents=True)
    data = {
        'schema': 'gatecar.plugin.v1',
        'id': plugin_id,
        'name': plugin_id,
        'version': '0.1.0',
        'entry': 'plugin.py',
    }
    data.update(manifest or {})
    (directory / 'gatecar-plugin.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    (directory / 'plugin.py').write_text(textwrap.dedent(source), encoding='utf-8')
    return directory


def row(host, plugin_id):
    return next(item for item in host.list() if item['id'] == plugin_id)


def test_host_version():
    from gatecar_version import VERSION
    assert HOST_VERSION == VERSION


def test_same_plugin_id_in_two_hosts_keeps_its_own_module(tmp_path):
    hosts=[]
    try:
        for number in (1,2):
            folder=tmp_path/str(number)/'plugins';folder.mkdir(parents=True)
            make_plugin(folder,'same-id',f'''
                import importlib
                VALUE={number}
                def setup(host):
                    host.provide('module_value',lambda:importlib.import_module(__name__).VALUE)
            ''')
            host=PluginHost(folder);hosts.append(host);assert host.enable('same-id')
        assert hosts[0].provides()['module_value']()==1
        assert hosts[1].provides()['module_value']()==2
        hosts[1].disable('same-id')
        assert hosts[0].provides()['module_value']()==1
    finally:
        for host in hosts:host.close()


def test_provide_duplicate_fails_plugin_only(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'alpha', """
        def setup(host):
            host.provide('controller', 'A')
    """)
    make_plugin(root, 'beta', """
        def setup(host):
            host.provide('controller', 'B')
    """)
    host = PluginHost(root)
    assert host.enable('alpha')
    assert host._provides['controller'] == 'A'
    assert host.enable('beta') is False
    assert row(host, 'alpha')['status'] == 'ok'
    assert row(host, 'beta')['status'] == 'failed'
    assert '已注册: controller' in row(host, 'beta')['error']
    assert host._provides['controller'] == 'A'


def test_require_and_replace_rollback(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'alpha', """
        def setup(host):
            host.provide('controller', 'A')
    """)
    make_plugin(root, 'gamma', """
        def setup(host):
            host.provide('controller', 'C', replace=True)
            host.provide('copy', host.require('controller'))
    """)
    host = PluginHost(root)
    assert host.enable('alpha')
    assert host.enable('gamma')
    assert host._provides['controller'] == 'C'
    assert host._provides['copy'] == 'C'
    assert host.disable('gamma')
    assert host._provides['controller'] == 'A'
    assert 'copy' not in host._provides


def test_override_real_attribute_restores(tmp_path):
    original = native_core.find_compiler
    root = plugins_root(tmp_path)
    make_plugin(root, 'overrider', """
        def setup(host):
            host.override('native_core.find_compiler', lambda: 'plugin-value')
    """)
    host = PluginHost(root)
    assert host.enable('overrider')
    try:
        assert native_core.find_compiler is not original
        assert native_core.find_compiler() == 'plugin-value'
    finally:
        assert host.disable('overrider')
    assert native_core.find_compiler is original
    assert row(host, 'overrider')['status'] == 'disabled'


def test_override_missing_target_reports_chinese_error(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'broken', """
        def setup(host):
            host.override('native_core.not_a_real_attribute', 1)
    """)
    host = PluginHost(root)
    assert host.enable('broken') is False
    item = row(host, 'broken')
    assert item['status'] == 'failed'
    assert '覆盖目标不存在: native_core.not_a_real_attribute' in item['error']


def test_missing_override_module_reports_target_message(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'nogomodule', """
        def setup(host):
            host.override('no_such_module_anywhere.Thing', 1)
    """)
    host = PluginHost(root)
    assert host.enable('nogomodule') is False
    assert '覆盖目标不存在: no_such_module_anywhere.Thing' in row(host, 'nogomodule')['error']


def test_setup_exception_is_isolated(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'bomb', """
        def setup(host):
            raise RuntimeError('boom')
    """)
    make_plugin(root, 'fine', """
        def setup(host):
            host.provide('ok', True)
    """)
    host = PluginHost(root)
    assert host.enable('bomb') is False
    item = row(host, 'bomb')
    assert item['status'] == 'failed'
    assert 'boom' in item['error']
    assert host.enable('fine')
    assert row(host, 'fine')['status'] == 'ok'
    assert host._provides['ok'] is True


def test_listener_failure_does_not_stop_others(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'listener', """
        state = {'ticks': 0}

        def setup(host):
            def bad():
                raise RuntimeError('bad listener')
            def good():
                state['ticks'] += 1
            host.on('tick', bad)
            host.on('tick', good)
            host.provide('test.ticks', lambda: state['ticks'])
    """)
    host = PluginHost(root)
    assert host.enable('listener')
    host.emit('tick')
    host.emit('tick')
    assert host._provides['test.ticks']() == 2
    assert any('bad listener' in entry['error'] for entry in host.errors)


def test_teardown_failure_still_rolls_back(tmp_path):
    original = native_core.find_compiler
    root = plugins_root(tmp_path)
    make_plugin(root, 'teardown', """
        def setup(host):
            host.provide('temp.value', 1)
            host.override('native_core.find_compiler', lambda: 'plugin-value')

        def teardown(host):
            raise RuntimeError('teardown boom')
    """)
    host = PluginHost(root)
    assert host.enable('teardown')
    assert 'temp.value' in host._provides
    assert host.disable('teardown')
    assert 'temp.value' not in host._provides
    assert native_core.find_compiler is original
    assert row(host, 'teardown')['status'] == 'disabled'
    assert any('teardown boom' in entry['error'] for entry in host.errors)


def test_repeated_enable_is_idempotent(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'once', """
        from pathlib import Path

        def setup(host):
            marker = Path(__file__).with_name('runs.txt')
            with marker.open('a', encoding='utf-8') as handle:
                handle.write('x')
    """)
    host = PluginHost(root)
    assert host.enable('once')
    assert host.enable('once')
    assert (root / 'once' / 'runs.txt').read_text(encoding='utf-8') == 'x'
    assert row(host, 'once')['status'] == 'ok'


def test_state_survives_new_host(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'persisted', """
        def setup(host):
            host.provide('persist.value', 42)
    """)
    host = PluginHost(root)
    assert host.enable('persisted')
    assert json.loads(host.state_path.read_text(encoding='utf-8')) == {'persisted': True}
    fresh = PluginHost(root)
    assert row(fresh, 'persisted')['status'] == 'ok'
    assert row(fresh, 'persisted')['enabled'] is True
    assert fresh._provides['persist.value'] == 42


@pytest.mark.parametrize('field', ['schema', 'id', 'name', 'version', 'entry'])
def test_missing_manifest_field(tmp_path, field):
    root = plugins_root(tmp_path)
    directory = root / 'broken'
    directory.mkdir()
    data = {
        'schema': 'gatecar.plugin.v1',
        'id': 'broken',
        'name': 'broken',
        'version': '0.1.0',
        'entry': 'plugin.py',
    }
    del data[field]
    (directory / 'gatecar-plugin.json').write_text(json.dumps(data), encoding='utf-8')
    (directory / 'plugin.py').write_text('def setup(host):\n    pass\n', encoding='utf-8')
    host = PluginHost(root)
    item = host.list()[0]
    assert item['status'] == 'failed'
    assert f'插件清单缺少 {field}' in item['error']
    assert host.enable(item['id']) is False


def test_requires_host_rejected(tmp_path):
    root = plugins_root(tmp_path)
    make_plugin(root, 'future', """
        def setup(host):
            pass
    """, manifest={'requires': {'host': '>=2.0'}})
    host = PluginHost(root)
    assert host.enable('future') is False
    item = row(host, 'future')
    assert item['status'] == 'failed'
    assert f'需要本体 >=2.0，当前 {HOST_VERSION}' in item['error']


def test_demo_plugin_counts_ticks_and_rolls_back(tmp_path):
    source = Path(__file__).resolve().parents[2] / 'examples' / 'plugins' / 'demo-controller'
    plugins = tmp_path / 'plugins'
    plugins.mkdir()
    shutil.copytree(source, plugins / 'demo-controller')
    original = native_core.find_compiler
    host = PluginHost(plugins)
    assert host.enable('demo-controller')
    try:
        item = row(host, 'demo-controller')
        assert item['status'] == 'ok'
        assert item['enabled'] is True
        controller = host._provides['controller']
        before = controller.ticks
        host.emit('tick')
        host.emit('tick')
        assert controller.ticks == before + 2
        assert native_core.find_compiler is not original
        assert native_core.find_compiler() == original()
    finally:
        assert host.disable('demo-controller')
    assert native_core.find_compiler is original
