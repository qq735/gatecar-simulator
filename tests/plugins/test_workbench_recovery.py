"""A lost state reply must not permanently lock Reset."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright
from gatecar_plugins.assembly import Application

ROOT=Path(__file__).resolve().parents[2]

def test_reset_recovers_from_unanswered_state_poll(tmp_path):
    config=json.loads((ROOT/'examples/browser.json').read_text())
    for name in ('storage.file','distribution.local','legacy.host','updates.github','storage.replays'):
        folder='installed' if name in ('legacy.host','distribution.local') else name
        config.setdefault('parameters',{}).setdefault(name,{})['root']=str(tmp_path/folder)
    with Application(config,ROOT/'examples') as app,sync_playwright() as p:
        browser=p.chromium.launch()
        try:
            page=browser.new_page()
            page.goto(app.kernel.root.get('transport.http').endpoint)
            page.wait_for_function('()=>window.__gatecarWorkbench?.ready')
            frame=page.locator('iframe[data-workbench-page="simulation"]').element_handle().content_frame()
            # Fault injection at the network boundary; mutations still reach
            # the actual workbench/session. One GET loses its reply completely.
            frame.evaluate('''() => {
                const fetch=window.fetch;let lost=false;
                window.fetch=(url, options)=>{
                    if(url==='/api/state' && !lost){
                        lost=true;window.lostStateReply=true;
                        return new Promise((resolve,reject)=>options?.signal?.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError'))));
                    }
                    return fetch(url,options);
                };
            }''')
            frame.wait_for_function('()=>window.lostStateReply===true')
            frame.locator('#reset').click()
            # In the broken UI this waits forever for the lost GET's busy flag.
            frame.wait_for_function('()=>!document.querySelector("#reset").disabled && document.querySelector("#run").textContent!=="请稍候…"',timeout=7000)
            frame.locator('#step20').click()
            frame.wait_for_function('()=>window.__threewheelTest.state.state.time_s===.02',timeout=5000)
        finally:browser.close()
