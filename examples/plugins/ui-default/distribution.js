export async function mount(ctx) {
  const title=document.createElement('h2');title.textContent='市场与应用更新';
  const sources=document.createElement('textarea');sources.setAttribute('aria-label','插件分发源');sources.value='[]';
  const path=document.createElement('input');path.setAttribute('aria-label','插件安装路径');path.placeholder='本机插件目录或 ZIP 路径';path.style.width='min(100%,600px)';
  const market=document.createElement('pre');market.setAttribute('aria-label','插件市场状态');
  const update=document.createElement('pre');update.setAttribute('aria-label','应用更新状态');
  const output=document.createElement('output');output.setAttribute('aria-live','polite');
  let updating=false;
  async function refreshUpdates(){if(updating)return;updating=true;try{update.textContent=JSON.stringify(await ctx.get('/api/updates'),null,2);}catch(error){if(error.name!=='AbortError')output.textContent=error.message;}finally{updating=false;}}
  async function refresh(){const [inventory,status]=await Promise.all([ctx.get('/api/market'),ctx.get('/api/updates')]);sources.value=JSON.stringify(inventory.sources||[],null,2);market.textContent=JSON.stringify(inventory.installed||inventory,null,2);update.textContent=JSON.stringify(status,null,2);}
  const navigation=document.createElement('nav');
  function action(text,fn){const button=document.createElement('button');button.type='button';button.textContent=text;ctx.listen(button,'click',async()=>{button.disabled=true;output.textContent='';try{await fn();}catch(e){if(e.name!=='AbortError')output.textContent=e.message;}finally{button.disabled=false;}});navigation.append(button);}
  action('保存分发源',async()=>{await ctx.command('market',{action:'sources',sources:JSON.parse(sources.value)});await refresh();output.textContent='分发源已保存。';});
  action('安装本机插件',async()=>{if(!path.value.trim())throw Error('请填写插件路径');await ctx.command('market',{action:'install',path:path.value.trim()});await refresh();output.textContent='已安装；将插件加入配置后重新启动以启用。';});
  action('检查应用更新',async()=>{await ctx.command('updates',{action:'check'});await refresh();});
  action('下载已检查更新',async()=>{await ctx.command('updates',{action:'download'});await refresh();});
  action('退出并安装更新',async()=>{await ctx.command('updates',{action:'install'});await refresh();});
  action('取消更新任务',async()=>{await ctx.command('updates',{action:'cancel'});await refresh();});
  action('刷新市场与更新',refresh);
  const sourceLabel=document.createElement('p');sourceLabel.textContent='分发源配置 JSON';
  ctx.element.append(title,sourceLabel,sources,path,navigation,output,market,update);
  await refresh();
  ctx.interval(refreshUpdates,1000);
}
