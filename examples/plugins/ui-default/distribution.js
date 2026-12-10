import {createUpdatePanel} from './update-ui.js';

function distributionSettings(ctx) {
  const settings=document.createElement('details');
  const summary=document.createElement('summary');summary.textContent='高级分发设置';
  const sources=document.createElement('textarea');sources.disabled=true;
  const label=document.createElement('label');label.append('插件分发源',sources);
  const path=document.createElement('input');path.setAttribute('aria-label','插件安装路径');
  path.placeholder='本机插件目录或 ZIP 路径';path.style.width='min(100%,600px)';
  const navigation=document.createElement('nav');
  const inventory=document.createElement('pre');inventory.setAttribute('aria-label','插件市场状态');
  const output=document.createElement('output');output.setAttribute('aria-live','polite');
  let loaded=false;
  async function refresh() {
    const result=await ctx.get('/api/market');
    sources.value=JSON.stringify(result.sources||[],null,2);
    sources.disabled=false;
    inventory.textContent=JSON.stringify(result.installed||[],null,2);
    loaded=true;
  }
  function action(text,callback) {
    const button=document.createElement('button');button.type='button';button.textContent=text;
    ctx.listen(button,'click',async()=>{
      button.disabled=true;output.textContent='';
      try{await callback();}catch(e){if(e.name!=='AbortError')output.textContent=e.message;}
      finally{button.disabled=false;}
    });
    navigation.append(button);
  }
  action('保存分发源',async()=>{
    await ctx.command('market',{action:'sources',sources:JSON.parse(sources.value)});
    await refresh();output.textContent='分发源已保存。';
  });
  action('安装本机插件',async()=>{
    if(!path.value.trim())throw Error('请填写插件路径');
    await ctx.command('market',{action:'install',path:path.value.trim()});
    await refresh();output.textContent='已安装；将插件加入配置后重新启动以启用。';
  });
  action('刷新已安装插件',refresh);
  ctx.listen(settings,'toggle',async()=>{
    if(settings.open&&!loaded){
      try{await refresh();}catch(e){if(e.name!=='AbortError')output.textContent=e.message;}
    }
  });
  settings.append(summary,label,path,navigation,output,inventory);
  return settings;
}

export async function mount(ctx) {
  const panel=createUpdatePanel({
    read:()=>ctx.get('/api/updates'),
    perform:(action,args)=>ctx.command('updates',{action,...args}),
    filePath:'/api/updates/file'
  });
  const settings=distributionSettings(ctx);
  function select(section) {
    settings.hidden=section==='updates';
    panel.element.hidden=section==='services'||section==='diagnostic';
  }
  select(document.body.dataset.workbenchView);
  ctx.element.append(panel.element,settings);
  ctx.cleanup(panel.close);
  ctx.subscribe('workbench.visibility',({section})=>{
    select(section);
    if(section==='updates')void panel.refresh();
  });
  await panel.refresh();
}
