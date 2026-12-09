"""One Windows entry point for both native vehicle kernels."""
import argparse
import json
import multiprocessing
import os
from pathlib import Path
import sys
import threading


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--verify',action='store_true',help='Exercise both kernels without a window')
    parser.add_argument('--verify-window',action='store_true',help='Open the desktop window and close after UI readiness')
    parser.add_argument('--verify-output',type=Path)
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--config',type=Path,help='V2 application composition')
    parser.add_argument('--legacy',action='store_true',help='Open the V1 compatibility application')
    parser.add_argument('--update-health',type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.data_dir:os.environ['GATECAR_DATA_HOME']=str(args.data_dir.resolve())
    from app_paths import BUILD_ROOT,DATA_ROOT
    if sys.stdout is None or sys.stderr is None:
        BUILD_ROOT.mkdir(parents=True,exist_ok=True)
        log=(BUILD_ROOT/'desktop.log').open('a',encoding='utf8',buffering=1)
        if sys.stdout is None:sys.stdout=log
        if sys.stderr is None:sys.stderr=log
    if not args.legacy and not args.verify:
        from gatecar_plugins.assembly import load
        config=args.config or Path(__file__).resolve().parent/'examples/desktop.json'
        report={}
        with load(config) as app:
            desktop=app.kernel.root.get('application.host')
            def verify_assembled():
                import time
                try:
                    deadline=time.monotonic()+45
                    while time.monotonic()<deadline:
                        if desktop.window.evaluate_js('Boolean(window.__gatecarV2 && window.__gatecarV2.diagnostics().mounts > 0 && (!document.querySelector("[data-ui-service=\\"ui.page.workbench\\"]") || window.__gatecarWorkbench?.ready === true))'):
                            report.update(ok=True,desktop_window=True)
                            if args.update_health:
                                from gatecar_version import VERSION
                                updater=app.kernel.root.get('application.updates')
                                from gatecar_updates.manager import health_path
                                path=health_path(args.update_health,updater.cache,DATA_ROOT)
                                path.parent.mkdir(parents=True,exist_ok=True)
                                path.write_text(json.dumps(dict(ok=True,version=VERSION)),encoding='utf-8')
                            return
                        time.sleep(.2)
                    raise RuntimeError('桌面界面未就绪')
                except Exception as error:
                    report.update(ok=False,error=str(error))
                    desktop.window.destroy()
                finally:
                    if args.verify_window: desktop.window.destroy()
            if args.verify_window or args.update_health: desktop.run(verify_assembled)
            else: desktop.run()
        if args.verify_output:
            args.verify_output.parent.mkdir(parents=True,exist_ok=True)
            args.verify_output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return 0 if not (args.verify_window or args.update_health) or report.get('ok') else 1
    root=Path(__file__).resolve().parent
    sys.path.insert(0,str(root/'threewheel'))
    from threewheel.server import Server
    from track import Track
    from gatecar_plugins.paths import profile_root
    server=Server(('127.0.0.1',0),Track(root/'threewheel/data/course.json'),
                  replay_dir=BUILD_ROOT/'replays',unified=True,plugin_dir=profile_root('unified',DATA_ROOT))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    report={}
    try:
        if args.verify:
            from workspace_controller import workspace_template,find_compiler
            from collision import _cad_plate_shape
            if not (root/'examples/controller.py').is_file():raise RuntimeError('缺少原版示例资源')
            template=workspace_template()
            if not template:raise RuntimeError('缺少工作区示例资源')
            report['collision_shape_source']=_cad_plate_shape()[1]
            if report['collision_shape_source']=='display-fallback-contours':raise RuntimeError('缺少三轮 CAD 碰撞资源')
            with server.lock:
                for model in ('differential','front_steer','differential'):
                    state=server.sim.reset({'drive_model':model,'mode':'demo'})
                    state=server.sim.step(4)
                    if state['state']['time_s']!=.02:raise RuntimeError('仿真步进验证失败')
                    report[model]=state['status']
                if find_compiler():
                    for model in ('differential','front_steer'):
                        server.sim.reset({'drive_model':model,'mode':'demo'})
                        server.sim.run_workspace(template,{})
                        state=server.sim.step(40)
                        if state['error'] or state['state']['speed_m_s']<=0:raise RuntimeError('冻结工作区验证失败：'+str(state['error']))
                    report['workspace_compiled']=True
                else:report['workspace_compiled']='skipped: C compiler unavailable'
                from gatecar_plugins.scenario_plugins import normalize_import
                from gatecar_version import VERSION
                import gatecar_updates
                identifier='controller-shared'
                if identifier not in {row['id'] for row in server.plugins.plugin_host.list()}:
                    server.plugins.plugins.install(normalize_import(root/'examples/plugins'/identifier))
                server.plugins.plugin_host.rescan()
                if not server.plugins.plugin_host.enable(identifier):raise RuntimeError('冻结控制器插件启用失败')
                for model in ('differential','front_steer'):
                    server.sim.reset({'drive_model':model,'mode':'demo'})
                    server.plugins.controllers.select(server.sim,'controller.shared',{'gain':0,'speed_m_s':.2})
                    if server.sim.step(20)['error']:raise RuntimeError('冻结控制器插件执行失败')
                server.plugins.plugin_host.disable(identifier)
                report['controller_plugins']=True
                report['version']=VERSION
                report['updater_helper']=Path(gatecar_updates.__file__).with_name('install.ps1').is_file()
                if not report['updater_helper']:raise RuntimeError('缺少更新安装助手')
            report['ok']=True
        else:
            import webview
            window=webview.create_window('GateCar · 车辆仿真',f'http://127.0.0.1:{server.server_port}',width=1440,height=960,min_size=(980,700))
            server.plugins.updater.request_exit=window.destroy
            if args.verify_window or args.update_health:
                def check():
                    import time
                    try:
                        for _ in range(60):
                            time.sleep(.5)
                            if window.evaluate_js('Boolean(window.__threewheelTest?.ready)'):
                                report.update(ok=True,desktop_window=True)
                                if args.update_health:
                                    from gatecar_version import VERSION
                                    path=args.update_health.resolve()
                                    if not path.is_relative_to(server.plugins.updater.cache.resolve()):raise ValueError('Invalid update health path')
                                    path.write_text(json.dumps(dict(ok=True,version=VERSION)),encoding='utf-8')
                                return
                        report.update(ok=False,error='桌面界面未就绪')
                    except Exception as error:
                        report.update(ok=False,error=str(error))
                    finally:
                        if args.verify_window:window.destroy()
                webview.start(check)
            else:webview.start()
    finally:
        server.shutdown();thread.join(timeout=5);server.server_close()
        if args.verify_output:
            args.verify_output.parent.mkdir(parents=True,exist_ok=True)
            args.verify_output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return 0 if not args.verify_window or report.get('ok') else 1


if __name__=='__main__':
    multiprocessing.freeze_support()
    try:raise SystemExit(main())
    except Exception:
        import traceback
        traceback.print_exc()
        raise SystemExit(1)
