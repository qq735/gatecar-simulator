"""Fresh-browser layout and actual canvas glyph measurements, including controls."""
import json
from pathlib import Path

import pytest

from gatecar_plugins.assembly import Application


ROOT = Path(__file__).resolve().parents[2]


CANVAS_PROBE = r'''(() => {
  window.__canvasTexts = [];
  const ids = new WeakMap(); let sequence = 0;
  const original = CanvasRenderingContext2D.prototype.fillText;
  CanvasRenderingContext2D.prototype.fillText = function(text, x, y, maxWidth) {
    if (!ids.has(this.canvas)) ids.set(this.canvas, ++sequence);
    const m = this.measureText(String(text));
    window.__canvasTexts.push({id:ids.get(this.canvas), text:String(text), width:this.canvas.width, height:this.canvas.height,
      left:x-m.actualBoundingBoxLeft, right:x+m.actualBoundingBoxRight,
      top:y-m.actualBoundingBoxAscent, bottom:y+m.actualBoundingBoxDescent,
      padding:this.lineWidth/2});
    return maxWidth === undefined ? original.call(this,text,x,y) : original.call(this,text,x,y,maxWidth);
  };
})();'''


MEASUREMENT = r'''() => {
  const intersection=(a,b)=>({left:Math.max(a.left,b.left),top:Math.max(a.top,b.top),right:Math.min(a.right,b.right),bottom:Math.min(a.bottom,b.bottom)});
  const overlaps=(a,b)=>Math.min(a.right,b.right)-Math.max(a.left,b.left)>1 && Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1;
  const inside=(box,bounds)=>box.left>=bounds.left-1 && box.right<=bounds.right+1 && box.top>=bounds.top-1 && box.bottom<=bounds.bottom+1;
  window.measureUI = (selector='body') => {
    const root=document.querySelector(selector);
    const panels=root.matches('[data-ui-service]')?[root]:[...root.querySelectorAll('[data-ui-service]')];
    const items=[],issues=[];
    let sequence=0;
    const visible=element=>element.checkVisibility({checkOpacity:true,checkVisibilityCSS:true});
    for(const panel of panels){
      if(!visible(panel))continue;
      const rect=panel.getBoundingClientRect(),style=getComputedStyle(panel);
      const content={left:rect.left+parseFloat(style.borderLeftWidth)+parseFloat(style.paddingLeft),right:rect.right-parseFloat(style.borderRightWidth)-parseFloat(style.paddingRight),top:rect.top+parseFloat(style.borderTopWidth)+parseFloat(style.paddingTop),bottom:rect.bottom-parseFloat(style.borderBottomWidth)-parseFloat(style.paddingBottom)};
      const add=(element,box,id)=>{
        // Ignore portions deliberately clipped inside scrolling containers.
        let clipped=box;
        for(let ancestor=element;ancestor&&ancestor!==panel;ancestor=ancestor.parentElement){
          const css=getComputedStyle(ancestor);
          if([css.overflow,css.overflowX,css.overflowY].some(value=>['auto','scroll','hidden','clip'].includes(value))){
            const r=ancestor.getBoundingClientRect();clipped=intersection(clipped,r);
          }
        }
        if(clipped.right<=clipped.left||clipped.bottom<=clipped.top)return;
        const item={element,id,box:clipped,panel:panel.dataset.uiService};items.push(item);
        if(!inside(clipped,content))issues.push({kind:'outside',id,panel:item.panel,box:clipped,content});
      };
      for(const element of panel.querySelectorAll('button,input,select,textarea,canvas')){
        if(!visible(element))continue;
        add(element,element.getBoundingClientRect(),element.dataset.measureId||element.getAttribute('aria-label')||element.textContent.trim()||element.tagName);
      }
      const walker=document.createTreeWalker(panel,NodeFilter.SHOW_TEXT);
      while(walker.nextNode()){
        const node=walker.currentNode,element=node.parentElement;
        if(!node.textContent.trim()||!visible(element)||element.closest('button,input,select,textarea,option,script,style'))continue;
        const range=document.createRange();range.selectNodeContents(node);
        const id=element.dataset.measureId||node.textContent.trim().slice(0,70)||String(++sequence);
        for(const rect of range.getClientRects())add(element,rect,id);
      }
    }
    for(let a=0;a<items.length;a++)for(let b=a+1;b<items.length;b++){
      const x=items[a],y=items[b];
      if(x.panel!==y.panel||x.element===y.element||x.element.contains(y.element)||y.element.contains(x.element))continue;
      if(overlaps(x.box,y.box))issues.push({kind:'overlap',ids:[x.id,y.id],panel:x.panel});
    }
    return {measured:items.length,panels:panels.length,issues,horizontalOverflow:document.documentElement.scrollWidth>innerWidth+1};
  };
  window.measureCanvas = (texts=window.__canvasTexts) => {
    const issues=[];
    for(const text of texts){
      if(text.left-text.padding<-.5||text.right+text.padding>text.width+.5||text.top-text.padding<-.5||text.bottom+text.padding>text.height+.5)issues.push({kind:'outside',text:text.text,id:text.id,bounds:text});
    }
    for(let a=0;a<texts.length;a++)for(let b=a+1;b<texts.length;b++)if(texts[a].id===texts[b].id&&overlaps(texts[a],texts[b]))issues.push({kind:'overlap',texts:[texts[a].text,texts[b].text]});
    return {measured:texts.length,issues};
  };
}'''


@pytest.mark.parametrize('name,width,height', [('desktop',1280,900),('mobile',390,844)])
def test_composed_layout_and_canvas_labels(name, width, height, tmp_path):
    playwright = pytest.importorskip('playwright.sync_api')
    config = json.loads((ROOT/'examples/browser.json').read_text(encoding='utf-8'))
    parameters=config.setdefault('parameters',{})
    for service, folder in [('storage.file','documents'),('legacy.host','installed'),('distribution.local','installed'),('updates.github','updates'),('storage.replays','replays')]:
        parameters.setdefault(service,{})['root']=str(tmp_path/folder)
    output=ROOT/'build/verification'
    output.mkdir(parents=True,exist_ok=True)
    with Application(config,ROOT/'examples') as app:
        host=app.kernel.root.get('transport.http')
        with playwright.sync_playwright() as runtime:
            browser=runtime.chromium.launch(headless=True)
            try:
                context=browser.new_context(viewport={'width':width,'height':height},extra_http_headers={'Cache-Control':'no-cache'})
                page=context.new_page()
                errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('requestfailed',lambda request:errors.append(request.url+': '+str(request.failure)))
                page.on('console',lambda message:errors.append(message.text) if message.type=='error' else None)
                page.add_init_script(CANVAS_PROBE)
                page.goto(host.endpoint)
                page.wait_for_function('window.__gatecarWorkbench?.ready===true')
                page.get_by_role('button',name='设置',exact=True).click()
                page.get_by_role('button',name='服务与执行链',exact=True).click()
                page.wait_for_function("document.querySelector('[data-ui-service=\"ui.panel.view3d\"]')?.dataset.viewReady==='true'")
                page.wait_for_function('window.__canvasTexts.length>0')
                page.evaluate('document.fonts.ready')
                page.evaluate(MEASUREMENT)
                # Three explicit bad fixtures prove the DOM validator detects
                # long overflow, sibling overlap and a label outside its chart.
                negative=page.evaluate(r'''() => {
                  const fixture=document.createElement('section');fixture.id='negative-layout';fixture.dataset.uiService='negative';fixture.style.cssText='position:fixed;left:0;top:0;width:200px;height:160px;padding:10px;background:white';
                  fixture.innerHTML='<span data-measure-id="overflow" style="white-space:nowrap">This deliberately overflowing label is far wider than its chart</span><span data-measure-id="overlap-a" style="position:absolute;left:20px;top:50px">Overlap</span><span data-measure-id="overlap-b" style="position:absolute;left:20px;top:50px">Overlap</span><span data-measure-id="outside" style="position:absolute;left:215px;top:100px">Outside</span>';
                  document.body.append(fixture);const result=measureUI('#negative-layout');fixture.remove();return result;
                }''')
                assert any(issue['kind']=='outside' and issue['id']=='overflow' for issue in negative['issues'])
                assert any(issue['kind']=='outside' and issue['id']=='outside' for issue in negative['issues'])
                assert any(issue['kind']=='overlap' and set(issue['ids'])=={'overlap-a','overlap-b'} for issue in negative['issues'])
                canvas_negative=page.evaluate(r'''() => {
                  const count=__canvasTexts.length,canvas=document.createElement('canvas');canvas.width=100;canvas.height=100;const ctx=canvas.getContext('2d');ctx.font='16px sans-serif';ctx.textBaseline='top';
                  ctx.fillText('Long label exceeding the texture boundary',5,0);ctx.fillText('outside',120,30);ctx.fillText('overlap-a',10,60);ctx.fillText('overlap-b',10,60);
                  const result=measureCanvas(__canvasTexts.slice(count));__canvasTexts.splice(count);return result;
                }''')
                assert len([issue for issue in canvas_negative['issues'] if issue['kind']=='outside'])>=2
                assert any(issue['kind']=='overlap' for issue in canvas_negative['issues'])
                measurements=page.evaluate('({dom:measureUI(),canvas:measureCanvas()})')
                (output/f'ui-layout-{name}.json').write_text(json.dumps(measurements,ensure_ascii=False,indent=2),encoding='utf-8')
                page.screenshot(path=str(output/f'ui-layout-{name}.png'),full_page=True)
                assert measurements['dom']['measured']>=30
                assert measurements['canvas']['measured']>=4
                assert measurements['dom']['horizontalOverflow'] is False
                assert measurements['dom']['issues']==[]
                assert measurements['canvas']['issues']==[]
                assert errors==[]
            finally:
                browser.close()
