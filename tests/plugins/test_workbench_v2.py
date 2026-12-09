import json
from pathlib import Path
import threading
import time

import pytest

from gatecar_kernel import Kernel, Plugin, Service, DependencyError
from gatecar_plugins.legacy_service import LegacyService
from gatecar_plugins.ui import UIHost, UIStaleError
from gatecar_plugins.workbench_plugins import InstalledV2


def package(directory, identifier='installed-ui', service='ui.panel.installed'):
    target = directory/identifier
    target.mkdir(parents=True,exist_ok=True)
    manifest = dict(schema='gatecar.plugin.v2',id=identifier,name=identifier,version='1.0.0',entry='entry.py',
                    provides=[dict(name=service,version='1.0.0')],inject=[])
    (target/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
    (target/'entry.py').write_text('''from pathlib import Path
def setup(ctx):
    resource=(Path(__file__).parent/'owned.txt').open('w')
    def close():
        resource.close()
        (Path(__file__).parent/'closed.txt').write_text('closed')
    ctx.cleanup(close)
    ctx.provide(SERVICE, {'schema':'gatecar.ui.v1','kind':'panel','title':'Installed panel','slot':'panels',
        'entry':'panel.js','assets':{'panel.js':{'body':'export function mount(){}','mime':'text/javascript'}}})
'''.replace('SERVICE',repr(service)),encoding='utf-8')
    return target


def application(tmp_path, providers=None):
    kernel = Kernel(providers=providers)
    legacy = LegacyService(tmp_path/'plugins',capabilities={'active_engine':'differential','track':True})
    shared, managers = {}, []
    def setup(ctx):
        before = dict(kernel.root.specs)
        manager = InstalledV2(kernel,legacy,shared)
        assert kernel.root.specs == before
        managers.append(manager)
        # Explicitly prove discovery cannot reenter the setup transaction.
        with pytest.raises(RuntimeError,match='busy'):
            manager.ensure()
        ctx.cleanup(manager.close)
        ctx.provide('application.workbench',manager)
    kernel.root.register(Plugin('workbench-anchor',setup,provides=(Service('application.workbench'),)))
    kernel.root.register(Plugin('configured-ui',lambda ctx:ctx.provide('ui.page.configured',{'configured':True}),
                                provides=(Service('ui.page.configured'),)))
    kernel.root.enable('configured-ui','workbench-anchor')
    return kernel,legacy,shared,managers


def test_installed_v2_ui_enable_disable_and_generations_share_application_kernel(tmp_path):
    target = package(tmp_path/'plugins')
    kernel,legacy,shared,managers = application(tmp_path)
    ui = UIHost(kernel.root)
    try:
        manager = managers[-1]
        rows = manager.list()
        assert rows[0]['id'] == 'installed-ui' and not rows[0]['enabled']
        assert manager.host.kernel is kernel
        assert manager.enable('installed-ui')
        registration = next(row for row in ui.catalog()['contributions'] if row['service']=='ui.panel.installed')
        assert not (target/'closed.txt').exists()
        assert manager.disable('installed-ui')
        assert (target/'closed.txt').read_text() == 'closed'
        with pytest.raises(UIStaleError):
            ui.require('ui.panel.installed',registration['generation'])
        with pytest.raises(DependencyError):
            kernel.root.get('ui.panel.installed')
        assert kernel.root.get('ui.page.configured') == {'configured':True}
    finally:
        ui.close()
        kernel.close()
        legacy.close()


def test_workbench_unload_cleans_managed_resources_and_preserves_restart_intent(tmp_path):
    target = package(tmp_path/'plugins')
    kernel,legacy,shared,managers = application(tmp_path)
    state_path = tmp_path/'plugins-v2-state.json'
    try:
        manager = managers[-1]
        assert manager.enable('installed-ui')
        assert json.loads(state_path.read_text()) == {'installed-ui':True}
        kernel.root.disable('workbench-anchor')
        assert manager.closed
        assert (target/'closed.txt').read_text() == 'closed'
        assert 'installed-ui' not in kernel.root.active
        assert 'configured-ui' in kernel.root.active
        assert json.loads(state_path.read_text()) == {'installed-ui':True}
        kernel.root.enable('workbench-anchor')
        restarted = managers[-1]
        assert restarted is not manager
        assert restarted.list()[0]['enabled']
        assert restarted.host is shared['host']
        assert kernel.root.specs['installed-ui'] is shared['owned']['installed-ui']
    finally:
        kernel.close()
        legacy.close()


def test_installed_id_cannot_overwrite_or_remove_configuration_plugin(tmp_path):
    package(tmp_path/'plugins',identifier='configured-ui',service='ui.page.configured')
    kernel,legacy,shared,managers = application(tmp_path)
    original = kernel.root.specs['configured-ui']
    try:
        manager = managers[-1]
        assert manager.list()[0]['status'] == 'failed'
        for method in ('enable','disable','reload','guard_id'):
            with pytest.raises(ValueError,match='configuration'):
                getattr(manager,method)('configured-ui')
        manager.disable_all()
        manager.rescan()
        assert kernel.root.specs['configured-ui'] is original
        assert kernel.root.get('ui.page.configured') == {'configured':True}
        assert (tmp_path/'plugins/configured-ui/entry.py').exists()
    finally:
        kernel.close()
        legacy.close()


def test_busy_kernel_management_returns_without_waiting_for_cleanup(tmp_path):
    package(tmp_path/'plugins')
    kernel,legacy,shared,managers = application(tmp_path)
    acquired,release = threading.Event(),threading.Event()
    def hold():
        with kernel._lock:
            acquired.set()
            release.wait(5)
    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert acquired.wait(2)
        started = time.monotonic()
        with pytest.raises(RuntimeError,match='busy'):
            managers[-1].list()
        assert time.monotonic()-started < .5
    finally:
        release.set()
        thread.join(2)
        kernel.close()
        legacy.close()


def test_enabled_installed_services_restore_in_new_application_kernel(tmp_path):
    package(tmp_path/'plugins',service='scene.installed')
    kernel,legacy,shared,managers = application(tmp_path)
    try:
        assert managers[-1].enable('installed-ui')
        assert managers[-1].list()[0]['assembly_required']
        assert 'scene.installed' in kernel.root.services()
    finally:
        kernel.close()
        legacy.close()
    restarted,legacy,shared,managers = application(tmp_path)
    try:
        row = managers[-1].list()[0]
        assert row['enabled'] and row['assembly_required']
        assert row['assembly_notice']
        assert managers[-1].host.kernel is restarted
    finally:
        restarted.close()
        legacy.close()


@pytest.mark.parametrize('rebuild_workbench',[False,True])
def test_model_change_blocks_incompatible_installed_v2_before_reactivation(tmp_path,rebuild_workbench):
    target = package(tmp_path/'plugins')
    path = target/'gatecar-plugin.json'
    manifest = json.loads(path.read_text())
    manifest['requires'] = {'engines':['differential']}
    path.write_text(json.dumps(manifest),encoding='utf-8')
    kernel,legacy,shared,managers = application(tmp_path)
    try:
        manager = managers[-1]
        assert manager.enable('installed-ui')
        if rebuild_workbench:
            kernel.root.disable('workbench-anchor')
        legacy.activate({'active_engine':'front_steer','track':True},object())
        if rebuild_workbench:
            kernel.root.enable('workbench-anchor')
            manager = managers[-1]
            # Old registered setup closures see refreshed metadata even before
            # the reconstructed manager handles its first HTTP request.
            assert 'installed-ui' not in kernel.root.active
        row = manager.list()[0]
        assert not row['enabled']
        assert row['compatibility_errors']
        assert 'installed-ui' not in kernel.root.active
        assert (target/'closed.txt').read_text() == 'closed'
        legacy.activate({'active_engine':'differential','track':True},object())
        assert manager.enable('installed-ui')
    finally:
        kernel.close()
        legacy.close()


def test_installed_service_cannot_ambiguate_active_configured_provider(tmp_path):
    target = package(tmp_path/'plugins',service='ui.page.configured')
    kernel,legacy,shared,managers = application(tmp_path)
    try:
        manager = managers[-1]
        assert not manager.enable('installed-ui')
        row = manager.list()[0]
        assert row['status'] == 'blocked'
        assert 'configuration' in row['error'] and 'rebuild' in row['error']
        assert kernel.root.get('ui.page.configured') == {'configured':True}
        assert kernel.root.services()['ui.page.configured']['provider'] == 'configured-ui'
        assert not (target/'owned.txt').exists()
    finally:
        kernel.close()
        legacy.close()


def test_enable_all_refuses_entire_conflicting_installed_batch_before_setup(tmp_path):
    first = package(tmp_path/'plugins',identifier='installed-first',service='ui.panel.shared')
    second = package(tmp_path/'plugins',identifier='installed-second',service='ui.panel.shared')
    kernel,legacy,shared,managers = application(tmp_path)
    try:
        manager = managers[-1]
        assert manager.enable_all() == {'installed-first':False,'installed-second':False}
        assert all(row['status'] == 'blocked' and 'configuration' in row['error'] for row in manager.list())
        assert 'ui.panel.shared' not in kernel.root.services()
        assert not (first/'owned.txt').exists()
        assert not (second/'owned.txt').exists()
        assert kernel.root.get('ui.page.configured') == {'configured':True}
    finally:
        kernel.close()
        legacy.close()


def test_explicit_configured_provider_remains_selected_when_installed_service_overlaps(tmp_path):
    package(tmp_path/'plugins',service='ui.page.configured')
    kernel,legacy,shared,managers = application(tmp_path,{'ui.page.configured':'configured-ui'})
    try:
        assert managers[-1].enable('installed-ui')
        assert kernel.root.get('ui.page.configured') == {'configured':True}
        assert kernel.root.services()['ui.page.configured']['provider'] == 'configured-ui'
    finally:
        kernel.close()
        legacy.close()
