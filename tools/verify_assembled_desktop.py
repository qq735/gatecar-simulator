"""Exercise the configured desktop provider in a real WebView and close it."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    from gatecar_plugins.assembly import Application
    parser = argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--screenshot',type=Path)
    args = parser.parse_args()
    config = json.loads((ROOT/'examples/desktop.json').read_text(encoding='utf-8'))
    report = {'ok':False}
    with tempfile.TemporaryDirectory(prefix='gatecar-desktop-') as directory:
        for name in ('storage.file','storage.replays','distribution.local','updates.github','legacy.host'):
            config.setdefault('parameters',{}).setdefault(name,{})['root'] = str(Path(directory)/name)
        with Application(config,ROOT/'examples') as app:
            desktop = app.kernel.root.get('host.desktop')
            def verify():
                try:
                    deadline = time.monotonic()+45
                    while time.monotonic()<deadline:
                        ready = desktop.window.evaluate_js('Boolean(window.__gatecarWorkbench?.ready && window.__gatecarWorkbench.state?.drive_model === "differential" && document.querySelectorAll("[data-vehicle-options] button").length >= 2)')
                        if ready: break
                        time.sleep(.2)
                    if not ready: raise RuntimeError('Configured desktop UI did not become ready')
                    desktop.window.evaluate_js('window.__gatecarV2.emit("workbench.vehicle", {model:"front_steer"})')
                    deadline = time.monotonic()+30
                    while time.monotonic()<deadline:
                        if desktop.window.evaluate_js('window.__gatecarWorkbench?.state?.drive_model === "front_steer"'): break
                        time.sleep(.2)
                    else: raise RuntimeError('Desktop four-wheel switch did not reach the active session')
                    report.update(ok=True,desktop_window=True,mounts=desktop.window.evaluate_js('window.__gatecarV2.diagnostics().mounts'),
                                  model=desktop.window.evaluate_js('window.__gatecarWorkbench.state.drive_model'))
                    if args.screenshot:
                        import ctypes
                        from ctypes import wintypes
                        from PIL import ImageGrab
                        rectangle = wintypes.RECT()
                        handle = desktop.window.native.Handle.ToInt64()
                        ctypes.windll.user32.GetWindowRect(wintypes.HWND(handle),ctypes.byref(rectangle))
                        args.screenshot.parent.mkdir(parents=True,exist_ok=True)
                        ImageGrab.grab(bbox=(rectangle.left,rectangle.top,rectangle.right,rectangle.bottom)).save(args.screenshot)
                except Exception as error: report.update(ok=False,error=str(error))
                finally: desktop.window.destroy()
            desktop.run(verify)
        report['resources_closed'] = True
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))
    return 0 if report['ok'] else 1


if __name__ == '__main__': raise SystemExit(main())
