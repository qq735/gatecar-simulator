import asyncio

import pytest

from gatecar_kernel import Dependency, DependencyError, Kernel, KernelError, Plugin, Service


def provider(identifier='store', value=None, events=None):
    def setup(ctx):
        ctx.provide('store', {} if value is None else value)
        if events is not None:
            events.append('start '+identifier)
            ctx.cleanup(lambda:events.append('stop '+identifier))
    return Plugin(identifier, setup, provides=(Service('store'),))


def test_host_service_discovery_obeys_scope_visibility_and_shadowing():
    kernel=Kernel();root=kernel.root
    root.register(provider('parent',{'source':'parent'}));root.enable('parent')
    child=root.child('first');sibling=root.child('second')
    child.register(provider('local',{'source':'child'}));child.enable('local')
    assert child.services('sto')['store']['value']=={'source':'child'}
    assert sibling.services()['store']['provider']=='parent'
    assert root.services()['store']['provider']=='parent'
    assert child.services('unrelated')=={}
    child.disable('local')
    assert child.services()['store']['value']=={'source':'parent'}
    kernel.close()


def test_dependency_order_disposal_and_rebind_to_new_provider():
    kernel=Kernel();root=kernel.root;events=[];readers=[]
    root.register(provider(events=events))
    def setup(ctx):
        store=ctx.require('store')
        readers.append(store)
        events.append('start reader')
        ctx.cleanup(lambda:events.append('stop reader'))
    root.register(Plugin('reader',setup,inject=(Dependency('store'),)))
    root.enable('reader','store')
    assert events==['start store','start reader']
    root.disable('store')
    assert events[-2:]==['stop reader','stop store']
    assert root.states['reader'][0]=='waiting'
    root.enable('store')
    assert root.states['reader'][0]=='active'
    assert readers[0] is not readers[1]
    kernel.close()


@pytest.mark.parametrize('mode',['missing','version','cycle','ambiguous'])
def test_graph_errors_happen_before_any_setup(mode):
    kernel=Kernel();root=kernel.root;effects=[]
    root.register(Plugin('reader',lambda ctx:effects.append('ran'),inject=(Dependency('store','>=2.0.0'),)))
    ids=['reader']
    if mode=='version':root.register(provider());ids.append('store')
    if mode=='cycle':
        root.register(Plugin('store',lambda ctx:None,provides=(Service('store','2.0.0'),),inject=(Dependency('store'),)))
        ids.append('store')
    if mode=='ambiguous':
        root.register(provider('one'));root.register(provider('two'));ids+=['one','two']
    with pytest.raises(DependencyError):root.enable(*ids)
    assert effects==[]
    assert not root.active
    kernel.close()


def test_failed_batch_cleans_resources_and_retains_previous_active_plugin(tmp_path):
    kernel=Kernel();root=kernel.root;files=[]
    root.register(provider('existing',value={'old':True}));root.enable('existing')
    def setup(ctx):
        file=(tmp_path/'resource').open('w')
        files.append(file);ctx.cleanup(file.close)
        ctx.provide('file',file)
    root.register(Plugin('file',setup,provides=(Service('file'),)))
    def fail(ctx):raise RuntimeError('broken')
    root.register(Plugin('broken',fail,inject=(Dependency('file'),)))
    with pytest.raises(RuntimeError,match='broken'):root.enable('broken','file')
    assert files[0].closed
    assert root.get('store')=={'old':True}
    with pytest.raises(DependencyError):root.get('file')
    kernel.close()


def test_scopes_shadow_parent_without_exposing_sibling_state():
    kernel=Kernel();root=kernel.root
    root.register(provider(value='parent'));root.enable('store')
    left=root.child('left');right=root.child('right')
    left.register(provider(value='left'));left.enable('store')
    observed=[]
    for scope in (left,right):
        scope.register(Plugin('reader',lambda ctx:observed.append((ctx.scope,ctx.require('store'))),inject=(Dependency('store'),)))
        scope.enable('reader')
    assert observed==[('app/left','left'),('app/right','parent')]
    root.disable('store')
    assert left.states['reader'][0]=='active'
    assert right.states['reader'][0]=='waiting'
    root.enable('store')
    assert observed[-1]==('app/right','parent')
    kernel.close()


def test_cleanup_continues_after_error_and_context_cannot_be_used_after_close():
    kernel=Kernel();scope=kernel.root.child('session');contexts=[];effects=[]
    def setup(ctx):
        contexts.append(ctx)
        ctx.cleanup(lambda:effects.append('closed'))
        def broken():raise RuntimeError('cleanup failed')
        ctx.cleanup(broken)
    scope.register(Plugin('effects',setup));scope.enable('effects')
    scope.close();scope.close()
    assert effects==['closed']
    assert any(e['action']=='cleanup-error' for e in kernel.events)
    with pytest.raises(KernelError):contexts[0].cleanup(lambda:None)
    with pytest.raises(KernelError):scope.get('anything')
    kernel.close()


def test_notifications_are_scoped_and_reentrant_mutation_is_rejected():
    kernel=Kernel();root=kernel.root;seen=[]
    def setup(ctx):
        ctx.on('sample',lambda value:seen.append((ctx.scope,value)))
        ctx.on('sample',lambda value:root.disable('observer'))
    root.register(Plugin('observer',setup));root.enable('observer')
    left=root.child('left');right=root.child('right')
    for scope in (left,right):
        scope.register(Plugin('observer',setup));scope.enable('observer')
    left.emit('sample',7)
    assert seen==[('app/left',7),('app',7)]
    assert any(e['action']=='event-error' for e in kernel.events)
    left.close();root.emit('sample',8)
    assert seen[-1]==('app',8)
    kernel.close()


def test_optional_dependency_and_declared_injection_only():
    kernel=Kernel();root=kernel.root;seen=[]
    def setup(ctx):
        seen.append(ctx.require('optional'))
        with pytest.raises(KernelError,match='Undeclared'):ctx.require('private')
    root.register(Plugin('reader',setup,inject=(Dependency('optional',optional=True),)))
    root.enable('reader');assert seen==[None]
    kernel.close()


def test_missing_declared_service_and_async_setup_roll_back():
    kernel=Kernel();root=kernel.root
    root.register(Plugin('missing',lambda ctx:None,provides=(Service('missing'),)))
    with pytest.raises(KernelError,match='did not provide'):root.enable('missing')
    async def setup(ctx):await asyncio.sleep(0)
    root.register(Plugin('async',setup))
    with pytest.raises(KernelError,match='Async'):root.enable('async')
    assert not root.active
    kernel.close()


def test_provider_selection_is_explicit():
    kernel=Kernel();scope=kernel.root.child('selected',providers={'store':'two'})
    scope.register(provider('one',1));scope.register(provider('two',2))
    scope.enable('one','two')
    assert scope.get('store')==2
    kernel.close()
