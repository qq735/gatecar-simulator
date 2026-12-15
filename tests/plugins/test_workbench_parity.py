"""The default application keeps the complete v1.2.1 workbench available."""
import http.client
import json
import base64
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit
import pytest

from gatecar_plugins.assembly import Application

ROOT=Path(__file__).resolve().parents[2]


def browser_failure(page,app,name,errors):
    output=ROOT/'build/verification'
    output.mkdir(parents=True,exist_ok=True)
    evidence={'backend':app.kernel.root.get('simulation.session').snapshot(),'browser_errors':list(errors)}
    try:
        evidence['ui']=page.evaluate('({health:window.__gatecarWorkbench,host:window.__gatecarV2?.diagnostics(),error:document.querySelector("[data-ui-error]")?.textContent})')
        evidence['frames']=[frame.evaluate('({url:location.href,error:document.querySelector("#error")?.textContent,timing:window.__threewheelTest?.getTiming(),render:window.__threewheelTest?.get3d(),viewport:{width:innerWidth,height:innerHeight,hidden:document.hidden}})') for frame in page.frames]
        page.screenshot(path=str(output/(name+'.png')),full_page=True,timeout=5000)
    except Exception as error:evidence['capture_error']=str(error)
    (output/(name+'.json')).write_text(json.dumps(evidence,ensure_ascii=False),encoding='utf-8')


def configuration(tmp_path):
    config=json.loads((ROOT/'examples/desktop.json').read_text(encoding='utf-8'))
    parameters=config.setdefault('parameters',{})
    for name,folder in [('storage.file','documents'),('legacy.host','installed'),
                        ('distribution.local','installed'),('updates.github','updates'),
                        ('storage.replays','replays')]:
        parameters.setdefault(name,{})['root']=str(tmp_path/folder)
    return config


def request(endpoint,path,body=None):
    url=urlsplit(endpoint)
    connection=http.client.HTTPConnection(url.hostname,url.port,timeout=10)
    try:
        connection.request('GET' if body is None else 'POST',path,
            body=None if body is None else json.dumps(body),headers={'Content-Type':'application/json'})
        response=connection.getresponse()
        data=response.read()
        return response.status,json.loads(data) if response.getheader('Content-Type','').startswith('application/json') else data
    finally:
        connection.close()


def test_default_desktop_retains_complete_v121_workbench(tmp_path):
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        host=app.kernel.root.get('transport.http')
        status,catalog=request(host.endpoint,'/api/catalog')
        assert status==200
        assert {row['capabilities'].get('engine') for row in catalog['engines']} >= {'differential','front_steer'}
        assert catalog.get('workbench'), 'The default desktop lost the v1.2.1 workbench and its feature routes'
        endpoint=catalog['workbench']['endpoint']
        for path,heading in [('/','运行方式'),('/hardware.html','连接实车'),
                             ('/replay.html','发车记录'),('/plugins/marketplace.html','插件市场')]:
            status,body=request(endpoint,path)
            assert status==200,(path,status)
            assert heading.encode() in body,path
        status,template=request(endpoint,'/api/controller/workspace/template')
        assert status==200 and template['files']
        assert request(endpoint,'/api/hardware/state')[0]==200
        assert request(endpoint,'/api/replays')[0]==200
        assert request(endpoint,'/api/plugin-market/v1')[0]==200
        assert request(endpoint,'/api/log.csv')[0]==200


def test_desktop_motion_uses_active_poll_and_interpolates_slow_cycles(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                page.goto(app.kernel.root.get('transport.http').endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                frame=page.locator('iframe[data-workbench-page="simulation"]').element_handle().content_frame()
                # Observe actual scheduled delays, independent of CI rendering speed.
                frame.evaluate("""() => {
                    const timer=window.setTimeout.bind(window);
                    window.pollDelays=[];
                    window.setTimeout=(callback,delay,...args)=>{
                        if(callback.name==='pollHostedState') pollDelays.push(delay);
                        return timer(callback,delay,...args);
                    };
                }""")
                frame.locator('#run').click()
                frame.wait_for_function('pollDelays.filter(ms=>ms<=40).length>=3',polling=50)
                session=app.kernel.root.get('simulation.session')
                packet=session.latest_engine_snapshot()
                packet['state']['time_s']=-1
                assert session.latest_engine_snapshot()['state']['time_s']>=0
                frame.locator('#pause').click()
                frame.evaluate('window.pollDelays=[]')
                frame.wait_for_function('pollDelays.includes(200)',polling=100)
                # Confirmed positions arrive 40 ms apart but simulation advances only
                # 20 ms. The delayed display must move between them, then stop.
                positions=frame.evaluate("""async () => {
                    const {ThreeView}=await import('./view3d.js');
                    const view=Object.create(ThreeView.prototype);
                    view.bufferByArrival=true;
                    view.renderTimeS=0;
                    view.poseSamples=[0,1,2].map(i=>({t:i*.02,x:i,arrivalMs:i*40,
                        y:0,yaw:0,left:0,right:0,speed:0,fan:0}));
                    const positions=[];
                    view._applyPose=pose=>positions.push(pose.x);
                    for(const now of [100,140,340]) view._renderBufferedPose(now);
                    return positions;
                }""")
                assert positions==pytest.approx([.5,1.5,2])
            finally:browser.close()


def test_default_desktop_exposes_both_vehicles_and_full_feature_navigation(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        host=app.kernel.root.get('transport.http')
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000})
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(host.endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                page.screenshot(path=str(ROOT/'build/verification/workbench-default.png'),full_page=True)
                # Model selection is committed before its replacement track finishes loading.
                track_url=app.kernel.root.get('application.workbench').endpoint+'/api/track'
                held=[]
                page.route(track_url,lambda route:held.append(route),times=1)
                try:
                    with page.expect_request(track_url):
                        page.get_by_role('button',name='四轮舵机 / 电磁门',exact=True).click()
                    page.wait_for_function('window.__gatecarWorkbench?.state?.drive_model==="front_steer"',polling=100)
                    assert request(host.endpoint,'/api/state')[1]['engine']['drive_model']=='front_steer'
                    assert len(held)==1
                finally:
                    for route in held:route.continue_()
                frame=page.frames[1]
                frame.wait_for_function('window.__threewheelTest?.get3d().displayModel==="front-steer"',polling=100)
                page.screenshot(path=str(ROOT/'build/verification/workbench-fourwheel.png'),full_page=True)
                page.get_by_role('button',name='三轮差速',exact=True).click()
                page.wait_for_function('window.__gatecarWorkbench?.state?.drive_model==="differential"',polling=100)
                simulation=page.frame_locator('iframe[data-workbench-page="simulation"]')
                simulation.locator('#run').click()
                page.wait_for_function('window.__gatecarWorkbench?.state?.state?.time_s>0.02',polling=100)
                simulation.locator('#pause').click()
                page.wait_for_function('window.__gatecarWorkbench?.running===false',polling=100)
                page.get_by_role('button',name='代码工作区',exact=True).click()
                simulation.locator('.cm-content').wait_for()
                assert simulation.get_by_role('button',name='新建',exact=True).is_visible()
                assert simulation.get_by_role('button',name='编译并运行',exact=True).is_visible()
                page.get_by_role('button',name='插件市场',exact=True).click()
                market=page.frame_locator('iframe[data-workbench-page="market"]')
                market.get_by_label('搜索插件',exact=True).wait_for()
                assert not market.get_by_role('navigation',name='插件市场').is_visible()
                assert not market.get_by_role('heading',name='插件市场',exact=True).is_visible()
                assert not market.get_by_label('本地插件包',exact=True).is_visible()
                page.get_by_role('button',name='安装插件',exact=True).click()
                market.get_by_label('本地插件包',exact=True).wait_for()
                assert market.get_by_label('本地插件包',exact=True).is_visible()
                assert market.get_by_label('GitHub 插件仓库链接',exact=True).is_visible()
                page.get_by_role('button',name='索引来源',exact=True).click()
                market.get_by_label('GitHub Raw 索引链接',exact=True).wait_for()
                assert not market.get_by_label('搜索插件',exact=True).is_visible()
                page.get_by_role('button',name='插件管理',exact=True).click()
                market.get_by_role('button',name='检查插件更新',exact=True).wait_for()
                assert not page.get_by_role('navigation',name='功能导航').is_visible()
                page.get_by_role('button',name='实车调试',exact=True).click()
                hardware=page.frame_locator('iframe[data-workbench-page="hardware"]')
                hardware.get_by_role('button',name='查看示例数据',exact=True).wait_for()
                page.get_by_role('button',name='发车回放',exact=True).click()
                replay=page.frame_locator('iframe[data-workbench-page="replay"]')
                replay.get_by_role('heading',name='发车记录',exact=True).wait_for()
                page.screenshot(path=str(ROOT/'build/verification/workbench-navigation.png'),full_page=True)
                assert errors==[],errors
            except Exception:
                browser_failure(page,app,'workbench-navigation-failure',errors)
                raise
            finally:
                browser.close()


def test_update_controls_belong_to_the_shell_or_standalone_plugin_section(tmp_path):
    import threading
    from threewheel.server import Server
    from track import Track
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app, playwright.sync_playwright() as runtime:
        browser=runtime.chromium.launch()
        try:
            page=browser.new_page()
            legacy_requests=[]
            page.on('request',lambda req:legacy_requests.append(req.url) if req.url.endswith('/api/plugin-updates') else None)
            page.goto(app.kernel.root.get('transport.http').endpoint+'/#simulation/modules')
            frame=page.frame_locator('iframe[data-workbench-page="simulation"]')
            frame.locator('#pluginList').get_by_role('button',name='恢复内置场地').wait_for()
            assert frame.get_by_label('应用更新状态').count()==0
            assert not frame.locator('#sensorPluginList').is_visible()
            page.get_by_role('button',name='传感器处理链',exact=True).click()
            frame.locator('#sensorPluginList').get_by_role('button',name='应用处理链并复位').wait_for()
            assert not frame.locator('#pluginList').is_visible()
            endpoint=app.kernel.root.get('application.workbench').endpoint
            page.route(endpoint+'/api/plugin-sensors/configure',lambda route:route.fulfill(
                status=400,content_type='application/json',body='{"error":"处理链配置验证失败"}'),times=1)
            frame.get_by_role('button',name='应用处理链并复位',exact=True).click()
            playwright.expect(frame.locator('#sensorPluginStatus')).to_have_text('处理链配置验证失败')
            assert frame.locator('#sensorPluginStatus').is_visible()
            page.get_by_role('button',name='插件模块',exact=True).click()
            frame.locator('#pluginList').get_by_role('button',name='恢复内置场地').wait_for()
            assert not frame.locator('#sensorPluginList').is_visible()
            page.get_by_role('button',name='设置',exact=True).click()
            page.get_by_role('button',name='检查更新',exact=True).wait_for()
            assert not legacy_requests

            with Server(('127.0.0.1',0),Track(ROOT/'threewheel/data/course.json'),unified=True,
                        plugin_dir=tmp_path/'standalone') as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    page.goto(f'http://127.0.0.1:{server.server_port}')
                    section=page.locator('#pluginList')
                    section.get_by_role('heading',level=3,name='当前版本',exact=False).wait_for()
                    section.get_by_role('button',name='检查更新',exact=True).wait_for()
                    assert len(legacy_requests)==1
                finally:
                    page.close()
                    server.shutdown()
                    thread.join()
        finally:browser.close()


def test_market_install_opens_management_and_standalone_keeps_its_navigation(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        endpoint=app.kernel.root.get('transport.http').endpoint
        workbench=app.kernel.root.get('application.workbench').endpoint
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page(viewport={'width':1600,'height':900})
                page.goto(endpoint+'/#plugins/sources')
                market=page.frame_locator('iframe[data-workbench-page="market"]')
                market.get_by_label('GitHub Raw 索引链接').wait_for()
                assert page.url.endswith('#market/sources')
                page.get_by_role('button',name='安装插件',exact=True).click()
                market.get_by_label('本机插件目录或文件路径').fill(str(ROOT/'examples/plugins/analysis-kit'))
                market.get_by_role('button',name='检查本机路径',exact=True).click()
                market.get_by_role('dialog').get_by_role('button',name='安装',exact=True).click()
                market.get_by_role('heading',name='波形回放与导出示例').wait_for()
                assert page.url.endswith('#plugins/installed')
                assert page.get_by_role('button',name='插件管理',exact=True).get_attribute('aria-current')=='page'
                page.goto(endpoint+'/#market/installed')
                market.get_by_role('button',name='检查插件更新').wait_for()
                assert page.url.endswith('#plugins/installed')

                page.goto(workbench+'/plugins/marketplace.html')
                standalone=page.get_by_role('navigation',name='插件市场')
                standalone.get_by_role('button',name='已安装',exact=True).click()
                page.get_by_role('heading',name='波形回放与导出示例').wait_for()
                standalone.get_by_role('button',name='发现插件',exact=True).click()
                assert page.get_by_label('搜索插件').is_visible()
            finally:
                browser.close()


def test_default_workbench_calibration_collision_and_csv_in_browser(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000})
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('console',lambda message:errors.append(message.text) if message.type=='error' else None)
                page.goto(app.kernel.root.get('transport.http').endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                simulation=page.frame_locator('iframe[data-workbench-page="simulation"]')
                page.get_by_role('button',name='传感器与标定',exact=True).click()
                simulation.locator('#camera_height_m').fill('0.25')
                simulation.locator('#applyCalibration').click()
                page.wait_for_function('window.__gatecarWorkbench?.state?.config?.camera_height_m===0.25',polling=100)
                simulation.locator('#restoreCalibration').click()
                page.wait_for_function('window.__gatecarWorkbench?.state?.config?.camera_height_m===0.2',polling=100)
                page.get_by_role('button',name='碰撞验证',exact=True).click()
                simulation.locator('#startCollisionTest').click()
                # Another 30 seconds are earned only by visible forward simulation progress.
                last_time=0
                deadline=time.monotonic()+90
                while True:
                    remaining_ms=int((deadline-time.monotonic())*1000)
                    assert remaining_ms>0, f'Collision still absent after 90 seconds; last simulation time {last_time}'
                    progress=page.wait_for_function("""last => {
                        const state = window.__gatecarWorkbench?.state;
                        if (state?.collision) return 'collision';
                        const seconds = state?.state?.time_s;
                        return seconds > last ? seconds : false;
                    }""",arg=last_time,polling=100,timeout=min(30000,remaining_ms))
                    try: observed=progress.json_value()
                    finally: progress.dispose()
                    if observed=='collision':break
                    last_time=observed
                assert simulation.locator('#collisionSummary').inner_text().startswith('已碰撞并停止')
                assert simulation.locator('#run').inner_text()=='重置后开始'
                simulation.locator('#showCollisionPoint').click()
                assert simulation.locator('#map').is_visible()
                with page.expect_download() as download:
                    simulation.locator('#csv').click()
                assert len(Path(download.value.path()).read_text(encoding='utf-8-sig').splitlines())>2
                page.screenshot(path=str(ROOT/'build/verification/workbench-collision.png'),full_page=True)
                assert errors==[],errors
            except Exception:
                browser_failure(page,app,'workbench-calibration-failure',errors)
                raise
            finally:
                browser.close()


def test_workbench_observes_real_steps_without_shell_animation_frames(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            page=browser.new_page()
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.on('requestfailed',lambda req:errors.append(f'{req.method} {req.url}: {req.failure}'))
            try:
                # Exercise state delivery separately from continuous-run throughput.
                page.add_init_script('if(window===window.parent)window.requestAnimationFrame=()=>0')
                page.goto(app.kernel.root.get('transport.http').endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                endpoint=app.kernel.root.get('application.workbench').endpoint
                simulation=page.frame_locator('iframe[data-workbench-page="simulation"]')
                for expected in [.02,.04]:
                    status,state=request(endpoint,'/api/step',{'ticks':4})
                    assert status==200,state
                    assert state['state']['time_s']==expected
                    page.wait_for_function('t=>window.__gatecarWorkbench?.state?.state?.time_s===t',arg=expected,polling=100)
                    assert simulation.locator('#time').inner_text()==f'{expected:.2f} s'
            except Exception:
                browser_failure(page,app,'workbench-no-shell-animation-failure',errors)
                raise
            finally:browser.close()


@pytest.mark.parametrize('model',['differential','front_steer'])
def test_retained_workspace_recording_camera_csv_and_restart(tmp_path,model):
    config=configuration(tmp_path)
    with Application(config,ROOT/'examples') as app:
        endpoint=app.kernel.root.get('application.workbench').endpoint
        status,state=request(endpoint,'/api/reset',{'drive_model':model,'mode':'demo'})
        assert status==200 and state['drive_model']==model,state
        status,template=request(endpoint,'/api/controller/workspace/template')
        assert status==200
        status,result=request(endpoint,'/api/controller/workspace/run',{'files':template['files'],'config':{'drive_model':model}})
        assert status==200,result
        assert result['state']['config']['mode']=='user_code'
        assert result['diagnostics']
        status,state=request(endpoint,'/api/step',{'ticks':40})
        assert status==200 and state['state']['time_s']==.2,state
        assert state['state']['speed_m_s']>0
        assert request(endpoint,'/api/stop',{})[0]==200
        status,csv=request(endpoint,'/api/log.csv')
        assert status==200 and len(csv.decode('utf-8-sig').splitlines())>2
        status,listing=request(endpoint,'/api/replays')
        assert status==200 and listing['runs']
        run=listing['runs'][0]
        assert run['frame_count']>0 and run['sample_count']>0,run
        status,recording=request(endpoint,'/api/replays/'+run['id'])
        assert status==200 and recording['frames']
        frame=recording['frames'][0]
        status,image=request(endpoint,f"/api/replays/{run['id']}/frames/{frame['index']}")
        assert status==200 and len(image)>1000
        # Retaining the same source also retains controller behavior on reset.
        assert request(endpoint,'/api/reset',{'drive_model':model,'mode':'user_code'})[0]==200
        assert request(endpoint,'/api/step',{'ticks':10})[1]['state']['speed_m_s']>0
        before=request(endpoint,'/api/state')[1]
        failed,error=request(endpoint,'/api/controller/workspace/run',{'files':{'main.c':'this is not valid C'},'config':{}})
        assert failed==400,error
        after=request(endpoint,'/api/state')[1]
        assert after['user_controller']==before['user_controller']
        assert after['state']['time_s']==before['state']['time_s']
        if model=='differential':
            assert request(endpoint,'/api/collision-test',{'scenario':'brick','speed_m_s':.4})[0]==200
            assert request(endpoint,'/api/reset',{'mode':'user_code'})[0]==200
            assert request(endpoint,'/api/step',{'ticks':10})[1]['state']['speed_m_s']>0
        workbench=app.kernel.root.get('application.workbench')
        from gatecar_plugins.scenario_plugins import SCHEMA,TRACK_FORMAT
        points=workbench.sim.read(lambda sim:sim.original_track.points.tolist())
        workbench.sim.load_plugin(dict(schema=SCHEMA,kind='track',id='retained-scene',name='Retained scene',
            track=dict(format=TRACK_FORMAT,name='Retained scene',width_m=.45,points=points)))
        workbench.sim.clear_plugin()
        assert request(endpoint,'/api/reset',{'mode':'user_code'})[0]==200
        assert request(endpoint,'/api/step',{'ticks':10})[1]['state']['speed_m_s']>0
        assert request(endpoint,'/api/reset',{'mode':'demo'})[0]==200
        assert request(endpoint,'/api/state')[1]['config']['mode']=='demo'
    with Application(config,ROOT/'examples') as app:
        endpoint=app.kernel.root.get('application.workbench').endpoint
        assert run['id'] in {item['id'] for item in request(endpoint,'/api/replays')[1]['runs']}
        assert request(endpoint,f"/api/replays/{run['id']}/frames/{frame['index']}")[1]==image


def test_market_local_inspection_enable_disable_remove_uses_shared_provider(tmp_path):
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        endpoint=app.kernel.root.get('application.workbench').endpoint
        assert request(endpoint,'/api/step',{'ticks':10})[0]==200
        before=request(endpoint,'/api/state')[1]
        prefix='/api/plugin-assistant/v1'
        status,inspection=request(endpoint,prefix+'/local',{'path':str(ROOT/'examples/plugins/analysis-kit')})
        assert status==200,inspection
        status,installed=request(endpoint,prefix+'/confirm',{'confirmation':inspection['confirmation']})
        assert status==201,installed
        after=request(endpoint,'/api/state')[1]
        assert after['state']['time_s']==before['state']['time_s']
        assert after['recording']==before['recording']
        identifier=installed['id']
        market=app.kernel.root.get('distribution.market')
        assert identifier in {item['id'] for item in market.installed()}
        host='/api/plugins/host/v1'
        status,enabled=request(endpoint,host+'/enable',{'id':identifier})
        assert status==200,enabled
        assert next(item for item in enabled['plugins'] if item['id']==identifier)['enabled']
        assert request(endpoint,'/api/state')[1]['state']['time_s']==before['state']['time_s']
        assert request(endpoint,host+'/disable',{'id':identifier})[0]==200
        status,removed=request(endpoint,'/api/plugins/v1/remove',{'id':identifier})
        assert status==200,removed
        assert identifier not in {item['id'] for item in market.installed()}


def test_hardware_demo_recording_and_workbench_unload_release_resources(tmp_path):
    app=Application(configuration(tmp_path),ROOT/'examples')
    workbench=app.kernel.root.get('application.workbench')
    endpoint=workbench.endpoint
    port=urlsplit(endpoint).port
    try:
        assert request(endpoint,'/api/hardware/connect',{'source':'demo'})[0]==200
        deadline=time.monotonic()+4
        while request(endpoint,'/api/hardware/state')[1]['received']<3:
            assert time.monotonic()<deadline
            time.sleep(.04)
        assert request(endpoint,'/api/hardware/record/start',{})[0]==200
        time.sleep(.15)
        assert request(endpoint,'/api/hardware/record/stop',{})[0]==200
        assert request(endpoint,'/api/hardware/log.csv')[0]==200
        assert any(item['source']=='vehicle' for item in request(endpoint,'/api/replays')[1]['runs'])
        app.kernel.root.disable('application.workbench')
        assert not workbench.thread.is_alive()
        assert workbench.hardware.snapshot()['status']=='disconnected'
        assert not workbench._requests
        with socket.socket() as probe:
            import os
            if os.name!='nt':probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            probe.bind(('127.0.0.1',port))
        assert app.kernel.root.get('simulation.session').state=='paused'
    finally:
        app.close()


def test_running_workbench_can_pause_and_single_step(tmp_path):
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        workbench=app.kernel.root.get('application.workbench')
        for _ in range(5):
            assert request(workbench.endpoint,'/api/run',{})[0]==200
            assert request(workbench.endpoint,'/api/pause',{})[0]==200
            assert not workbench.state()['workbench_running']
        assert request(workbench.endpoint,'/api/run',{})[0]==200
        status,state=request(workbench.endpoint,'/api/step',{'ticks':4})
        assert status==200,state
        assert app.kernel.root.get('simulation.session').state=='paused'
        assert not workbench.state()['workbench_running']


def test_ui_unload_and_tab_close_pause_driver_and_workbench_close_saves_recording(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        workbench=app.kernel.root.get('application.workbench')
        replays=app.kernel.root.get('storage.replays')
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                endpoint=app.kernel.root.get('transport.http').endpoint
                page.goto(endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                assert request(workbench.endpoint,'/api/run',{})[0]==200
                assert workbench.state()['workbench_running']
                # The SDK disposes the old shell and reloads this tab on invalidation.
                # Hold that navigation until the replacement shell can serve its document.
                pending=[]
                page.route(endpoint+'/',lambda route:pending.append(route),times=1)
                with page.expect_navigation(wait_until='domcontentloaded') as restored:
                    app.kernel.root.disable('ui-default')
                    deadline=time.monotonic()+5
                    while workbench.state()['workbench_running']:
                        assert time.monotonic()<deadline,'Unloading the UI did not pause the driver'
                        page.wait_for_timeout(50)
                    deadline=time.monotonic()+30
                    while not pending:
                        assert time.monotonic()<deadline,'The disposed shell did not reload'
                        page.wait_for_timeout(50)
                    assert pending[0].request.is_navigation_request()
                    assert pending[0].request.frame==page.main_frame
                    app.kernel.root.enable('ui-default')
                    pending[0].continue_()
                assert restored.value.ok
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                assert request(workbench.endpoint,'/api/run',{})[0]==200
                page.frame_locator('iframe[data-workbench-page="simulation"]').locator('body').evaluate('''() => {
                    const until=performance.now()+6500;
                    while(performance.now()<until){}
                }''')
                assert workbench.state()['workbench_running'], 'A busy renderer must not be treated as a closed client'
                page.close()
                deadline=time.monotonic()+8
                while workbench.state()['workbench_running']:
                    assert time.monotonic()<deadline
                    time.sleep(.05)
                assert any(row['active'] for row in replays.list())
                app.kernel.root.disable('application.workbench')
                assert all(not row['active'] for row in replays.list())
            finally:
                browser.close()


def test_workbench_rejects_split_install_roots_before_serving_ui(tmp_path):
    config=configuration(tmp_path)
    config['parameters']['legacy.host']['root']=str(tmp_path/'other-installed')
    with pytest.raises(Exception,match='root.*match'):
        Application(config,ROOT/'examples')


@pytest.mark.parametrize('path',['/api/ui','/api/state'])
def test_transient_host_poll_failure_keeps_workbench_and_recovers(tmp_path,path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        endpoint=app.kernel.root.get('transport.http').endpoint
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                page.goto(endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                page.route(endpoint+path,lambda route:route.fulfill(status=503,content_type='application/json',
                    body='{"error":"Temporary transport failure"}'),times=1)
                page.wait_for_function('document.querySelector("[data-ui-error]")?.textContent.includes("Temporary transport failure")',polling=100)
                assert not page.evaluate('window.__gatecarV2.diagnostics().closed'), 'A transient read must not unload the entire UI'
                assert page.evaluate('window.__gatecarWorkbench.ready')
                page.wait_for_function('document.querySelector("[data-ui-error]")?.textContent===""',polling=100)
                page.get_by_role('button',name='四轮舵机 / 电磁门',exact=True).click()
                page.wait_for_function('window.__gatecarWorkbench?.state?.drive_model==="front_steer"',polling=100)
                assert request(endpoint,'/api/state')[1]['engine']['drive_model']=='front_steer'
            finally:
                browser.close()


def test_market_installed_v2_ui_lifecycle_and_configuration_guard(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    package=tmp_path/'source'/'restored-ui'
    package.mkdir(parents=True)
    (package/'gatecar-plugin.json').write_text(json.dumps(dict(schema='gatecar.plugin.v2',id='restored-ui',
        name='Restored UI',version='1.0.0',entry='entry.py',provides=[dict(name='ui.panel.restored',version='1.0.0')],inject=[])),encoding='utf-8')
    (package/'entry.py').write_text('''from pathlib import Path
def setup(ctx):
    ctx.cleanup(lambda:(Path(__file__).parent/'closed.txt').write_text('closed'))
    ctx.provide('ui.panel.restored',dict(schema='gatecar.ui.v1',kind='panel',title='Restored UI',slot='panels',entry='panel.js',
        assets={'panel.js':dict(mime='text/javascript',body="export function mount(ctx){ctx.element.textContent='Restored UI is active';ctx.cleanup(()=>window.restoredUIClosed=true);}")}))
''',encoding='utf-8')
    config=configuration(tmp_path)
    with Application(config,ROOT/'examples') as app:
        endpoint=app.kernel.root.get('application.workbench').endpoint
        status,inspection=request(endpoint,'/api/plugin-assistant/v1/local',{'path':str(package)})
        assert status==200,inspection
        status,result=request(endpoint,'/api/plugin-assistant/v1/confirm',{'confirmation':inspection['confirmation']})
        assert status==201,result
        assert any(row['id']=='restored-ui' and row['schema']=='gatecar.plugin.v2' for row in request(endpoint,'/api/plugins/host/v1')[1]['plugins'])
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page(viewport={'width':1280,'height':900})
                page.goto(app.kernel.root.get('transport.http').endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                page.get_by_role('button',name='设置',exact=True).click()
                page.get_by_role('button',name='服务与执行链',exact=True).click()
                assert request(endpoint,'/api/plugins/host/v1/enable',{'id':'restored-ui'})[0]==200
                page.get_by_text('Restored UI is active',exact=True).wait_for()
                assert request(endpoint,'/api/plugins/host/v1/disable',{'id':'restored-ui'})[0]==200
                page.wait_for_function('window.restoredUIClosed===true')
                assert not page.get_by_text('Restored UI is active',exact=True).count()
                assert (tmp_path/'installed/plugins/restored-ui/closed.txt').read_text()=='closed'
                assert request(endpoint,'/api/plugins/host/v1/enable',{'id':'restored-ui'})[0]==200
            finally:
                browser.close()
        original=app.kernel.root.specs['ui-default']
        status,inspection=request(endpoint,'/api/plugin-assistant/v1/local',{'path':str(ROOT/'examples/plugins/ui-default')})
        assert status==200,inspection
        status,result=request(endpoint,'/api/plugin-assistant/v1/confirm',{'confirmation':inspection['confirmation']})
        assert status==400 and 'configuration' in result['error'],result
        assert app.kernel.root.specs['ui-default'] is original
        assert not (tmp_path/'installed/plugins/ui-default').exists()
        app.kernel.root.disable('application.workbench')
        assert 'restored-ui' not in app.kernel.root.active
        assert (tmp_path/'installed/plugins/restored-ui/closed.txt').exists()
    with Application(config,ROOT/'examples') as app:
        endpoint=app.kernel.root.get('application.workbench').endpoint
        rows=request(endpoint,'/api/plugins/host/v1')[1]['plugins']
        assert next(row for row in rows if row['id']=='restored-ui')['enabled']
        assert request(endpoint,'/api/plugins/v1/remove',{'id':'restored-ui'})[0]==200
        assert not (tmp_path/'installed/plugins/restored-ui').exists()
def test_workbench_hidden_view_recovers_without_canvas_errors(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1000})
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(app.kernel.root.get('transport.http').endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                frame=page.frames[1]
                frame.evaluate("window.__threewheelTest.setView('2d')")
                page.locator('iframe[data-workbench-page="simulation"]').evaluate('(frame)=>frame.hidden=true')
                page.wait_for_timeout(300)
                page.locator('iframe[data-workbench-page="simulation"]').evaluate('(frame)=>frame.hidden=false')
                frame.wait_for_function('document.querySelector("#map").width>90',polling=100)
                assert errors==[],errors
            finally:browser.close()


def test_workbench_state_updates_without_animation_frames(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            page=browser.new_page()
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.on('requestfailed',lambda req:errors.append(f'{req.method} {req.url}: {req.failure}'))
            try:
                page.goto(app.kernel.root.get('transport.http').endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                frame=page.frames[1]
                frame.evaluate('window.requestAnimationFrame=()=>0')
                page.wait_for_timeout(400)
                request(app.kernel.root.get('application.workbench').endpoint,'/api/run',{})
                page.wait_for_function('window.__gatecarWorkbench?.state?.state?.time_s>0.2',polling=100,timeout=8000)
            except Exception:
                browser_failure(page,app,'workbench-no-animation-failure',errors)
                raise
            finally:browser.close()


def test_cached_page_restore_rebuilds_ui_without_resuming_driver(tmp_path):
    playwright=pytest.importorskip('playwright.sync_api')
    with Application(configuration(tmp_path),ROOT/'examples') as app:
        endpoint=app.kernel.root.get('transport.http').endpoint
        workbench=app.kernel.root.get('application.workbench')
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                page.goto(endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                request(workbench.endpoint,'/api/run',{})
                page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
                assert page.evaluate('window.__gatecarV2.diagnostics().closed')
                with page.expect_navigation(wait_until='domcontentloaded'):
                    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
                page.wait_for_function('window.__gatecarWorkbench?.ready===true',polling=100)
                assert not page.evaluate('window.__gatecarV2.diagnostics().closed')
                deadline=time.monotonic()+8
                while workbench.state()['workbench_running']:
                    assert time.monotonic()<deadline
                    page.wait_for_timeout(50)
                assert not workbench.state()['workbench_running']
            finally:browser.close()
