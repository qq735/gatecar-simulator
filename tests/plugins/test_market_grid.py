import json,re,os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from gatecar_plugins.assembly import Application
from gatecar_plugins.scenario_plugins import normalize_import
from test_workbench_viewport import browser_configuration,ROOT

def test_discovery_and_management_use_three_columns_and_adapt(tmp_path):
    with Application(browser_configuration(tmp_path/'app'),ROOT/'examples') as app,sync_playwright() as p:
        library=app.kernel.root.get('application.workbench').plugins
        settings=library.market.load()
        settings['sources']=[dict(title='验收目录',url='https://raw.githubusercontent.com/example/catalog/main/index.json')]
        library.market.save(settings)
        offers=[]
        for number in range(6):
            identifier=f'grid-example-{number}';directory=tmp_path/identifier;directory.mkdir()
            manifest=dict(schema='gatecar.plugin.v2',id=identifier,name=f'布局验收插件 {number}',version='1.0.0',entry='entry.py',requires={'kernel':'>=2.0.0'},provides=[dict(name=f'ui.panel.grid{number}',version='1.0.0')],inject=[])
            (directory/'gatecar-plugin.json').write_text(json.dumps(manifest),encoding='utf-8')
            (directory/'entry.py').write_text('def setup(ctx): pass\n')
            library.plugins.install(normalize_import(directory))
            offers.append(dict(id=identifier,name=manifest['name'],kind='code',category='界面与外观',author='test',engines=['differential'],description='用于布局验收的独立插件',versions=[dict(version='1.0.0',compatible=True,requires_host='>=1.4.4',github_url='https://github.com/example/'+identifier,commit='a'*40)]))
        library.plugin_host.rescan()
        browser=p.chromium.launch()
        try:
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            # A fixed catalog isolates layout from external index availability.
            page.route('**/api/plugin-market/v1/browse',lambda route:route.fulfill(content_type='application/json',body=json.dumps(dict(schema='gatecar.market.v1',title='验收目录',plugins=offers))))
            page.goto(app.kernel.root.get('transport.http').endpoint)
            page.get_by_role('button',name='插件市场',exact=True).click()
            market=page.locator('iframe[data-workbench-page="market"]').element_handle().content_frame()
            market.get_by_role('button',name=re.compile('^浏览 ')).first.click()
            expect(market.locator('#offers article')).to_have_count(6)
            for width,columns in ((1440,3),(900,2),(390,1)):
                page.set_viewport_size({'width':width,'height':1000})
                for route,selector in (('插件市场','#offers'),('插件管理','#installedRows')):
                    page.get_by_role('button',name=route,exact=True).click()
                    rows=market.locator(selector+' article')
                    if selector=='#offers' and rows.count()==0:
                        market.get_by_role('button',name=re.compile('^浏览 ')).first.click()
                    expect(rows).to_have_count(6)
                    expect(rows.first).to_be_visible()
                    # Navigation crosses two postMessage boundaries. Read and
                    # validate the layout in one animation frame, so a queued
                    # section change cannot hide the rows between two reads.
                    boxes=market.wait_for_function('''({selector,columns})=>{
                        const boxes=[...document.querySelectorAll(selector+' article')].map(n=>{
                            const b=n.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width};
                        });
                        return boxes.length===6&&boxes.every(b=>b.w>0)&&
                            boxes.filter(b=>Math.abs(b.y-boxes[0].y)<1).length===columns&&
                            boxes[columns].y>boxes[0].y&&boxes;
                    }''',arg=dict(selector=selector,columns=columns),timeout=5000).json_value()
                    assert sum(abs(b['y']-boxes[0]['y'])<1 for b in boxes)==columns,(width,selector,boxes)
                    assert boxes[columns]['y']>boxes[0]['y']
                    assert market.evaluate('()=>document.documentElement.scrollWidth<=innerWidth+1')
                    if width==1440 and (output:=os.environ.get('GATECAR_EVIDENCE_DIR')):
                        directory=Path(output);directory.mkdir(parents=True,exist_ok=True)
                        page.screenshot(path=str(directory/('plugin-market-three-columns.png' if selector=='#offers' else 'plugin-management-three-columns.png')))
            assert not errors,errors
        finally:browser.close()
