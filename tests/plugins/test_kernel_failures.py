import pytest

from gatecar_kernel import Dependency, DependencyError, Kernel, KernelError, Plugin, Service


def test_system_exit_during_setup_rolls_back_registered_resources(tmp_path):
    kernel=Kernel();files=[]
    def setup(ctx):
        file=(tmp_path/'resource').open('w');files.append(file)
        ctx.cleanup(file.close)
        raise SystemExit('plugin exited')
    kernel.root.register(Plugin('exiting',setup))
    with pytest.raises(SystemExit):kernel.root.enable('exiting')
    assert files[0].closed
    assert not kernel.root.active
    kernel.close()


def test_cleanup_exit_cannot_prevent_other_resource_disposal():
    kernel=Kernel();closed=[]
    def setup(ctx):
        ctx.cleanup(lambda:closed.append(True))
        def exit():raise SystemExit()
        ctx.cleanup(exit)
    kernel.root.register(Plugin('exiting',setup));kernel.root.enable('exiting')
    kernel.close();assert closed==[True]


def test_optional_consumer_restarts_with_none_when_provider_is_disabled():
    kernel=Kernel();seen=[]
    kernel.root.register(Plugin('store',lambda ctx:ctx.provide('store',1),provides=(Service('store'),)))
    kernel.root.register(Plugin('reader',lambda ctx:seen.append(ctx.require('store')),inject=(Dependency('store',optional=True),)))
    kernel.root.enable('store','reader')
    kernel.root.disable('store')
    assert seen==[1,None]
    assert kernel.root.states['reader'][0]=='active'
    kernel.close()


def test_automatic_resume_exit_does_not_report_provider_activation_as_failed():
    kernel=Kernel();calls=[]
    kernel.root.register(Plugin('store',lambda ctx:ctx.provide('store',{}),provides=(Service('store'),)))
    def setup(ctx):
        calls.append(True)
        if len(calls)>1:raise SystemExit('consumer exited during resume')
    kernel.root.register(Plugin('reader',setup,inject=(Dependency('store'),)))
    kernel.root.enable('reader','store');kernel.root.disable('store')
    kernel.root.enable('store')
    assert kernel.root.get('store')=={}
    assert kernel.root.states['reader'][0]=='failed'
    kernel.close()


def test_explicit_retry_does_not_lose_existing_waiting_intent():
    kernel=Kernel()
    kernel.root.register(Plugin('reader',lambda ctx:None,inject=(Dependency('store'),)))
    assert not kernel.root.restore('reader')
    with pytest.raises(DependencyError):kernel.root.enable('reader')
    assert kernel.root.states['reader'][0]=='waiting'
    kernel.root.register(Plugin('store',lambda ctx:ctx.provide('store',1),provides=(Service('store'),)))
    kernel.root.enable('store')
    assert kernel.root.states['reader'][0]=='active'
    kernel.close()


def test_explicit_setup_failure_cancels_automatic_waiter_retries():
    kernel=Kernel();calls=[]
    kernel.root.register(Plugin('reader',lambda ctx:None,inject=(Dependency('store'),)))
    def broken(ctx):
        calls.append(True)
        raise RuntimeError('entry broken')
    kernel.root.register(Plugin('broken',broken))
    assert not kernel.root.restore('reader','broken')
    with pytest.raises(RuntimeError):kernel.root.enable('broken')
    kernel.root.register(Plugin('store',lambda ctx:ctx.provide('store',1),provides=(Service('store'),)))
    kernel.root.enable('store')
    assert calls==[True]
    assert kernel.root.states['broken'][0]=='failed'
    kernel.close()
