import sys,threading,tempfile,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'threewheel'),str(root)]
from threewheel.server import Server
from track import Track
from playwright.sync_api import sync_playwright
out=root/'build/ui-evidence';out.mkdir(parents=True,exist_ok=True)
if __name__=='__main__':
 with tempfile.TemporaryDirectory() as data:
  s=Server(('127.0.0.1',0),Track(root/'threewheel/data/course.json'),unified=True,plugin_dir=Path(data)/'plugins',replay_dir=Path(data)/'replays')
  thread=threading.Thread(target=s.serve_forever,daemon=True);thread.start()
  try:
   with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    page=browser.new_page(viewport={'width':1500,'height':1050});errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
    page.goto(f'http://127.0.0.1:{s.server_port}');page.wait_for_function('window.__threewheelTest?.ready');page.wait_for_timeout(1500)
    page.screenshot(path=str(out/'unified-threewheel.png'),full_page=True)
    page.select_option('#driveModel','front_steer');page.wait_for_function("window.__threewheelTest.state.drive_model==='front_steer'")
    page.click('#step20');page.wait_for_function('window.__threewheelTest.state.state.time_s>=.02')
    page.screenshot(path=str(out/'unified-original.png'),full_page=True)
    page.select_option('#driveModel','differential');page.wait_for_function("window.__threewheelTest.state.drive_model==='differential'")
    page.click('#codeTab');page.wait_for_selector('.cm-editor');page.screenshot(path=str(out/'unified-editor.png'),full_page=True)
    page.goto(f'http://127.0.0.1:{s.server_port}/plugins/marketplace.html');page.wait_for_timeout(1000);page.screenshot(path=str(out/'unified-market.png'),full_page=True)
    import zipfile
    package=Path(data)/'ui-large.zip'
    with zipfile.ZipFile(package,'w') as z:
     z.writestr('gatecar-plugin.json',json.dumps({'schema':'gatecar.plugin.v1','id':'ui-large','name':'界面大包测试','version':'1.0.0','entry':'plugin.py'}))
     z.writestr('plugin.py','def setup(host):\n host.command("reset","复位测试",lambda sim,args:sim.reset(sim.cfg))\n')
     with z.open('assets/payload.bin','w') as stream:
      for _ in range(33):stream.write(b'X'*1048576)
    page.set_input_files('#localPackage',str(package));page.locator('#localForm button').click();page.wait_for_selector('#installDialog[open]');page.locator('#installDialog button[value=install]').click();page.wait_for_function("document.getElementById('marketStatus').textContent.includes('安装完成')")
    page.screenshot(path=str(out/'unified-large-installed.png'),full_page=True)
    page.goto(f'http://127.0.0.1:{s.server_port}');page.wait_for_function('window.__threewheelTest?.ready');page.locator('#pluginList button').filter(has_text='启用').click();page.wait_for_selector('#extensionTools button',state='attached');page.locator('#extensionTools').locator('..').locator('summary').click()
    page.select_option('#driveModel','front_steer');page.wait_for_function("window.__threewheelTest.state.drive_model==='front_steer'");page.get_by_role('button',name='复位测试',exact=True).click();page.wait_for_timeout(600)
    page.screenshot(path=str(out/'unified-plugin-enabled.png'),full_page=True)
    page.goto(f'http://127.0.0.1:{s.server_port}/replay.html');page.wait_for_timeout(1000);page.screenshot(path=str(out/'unified-replays.png'),full_page=True)
    print(json.dumps({'errors':errors,'large_bytes':package.stat().st_size},ensure_ascii=False));browser.close()
    if errors:raise RuntimeError(errors)
  finally:s.shutdown();thread.join();s.server_close()
