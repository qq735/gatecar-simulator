const SECTIONS = {
  simulation: [['运行与视图','run'],['车辆与场地','vehicle'],['传感器与标定','calibration'],['传感器处理链','sensors'],['碰撞验证','collision'],['插件模块','modules']],
  code: [['多文件编辑与编译','code']],
  hardware: [['连接与遥测','hardware']],
  replay: [['运行记录与时间轴','replay'],['诊断回放','diagnostic']],
  market: [['发现插件','discover'],['安装插件','install'],['索引来源','sources']],
  plugins: [['已安装插件','installed']],
  settings: [['应用更新','updates'],['服务与执行链','services']]
};
const MODEL_NAMES = {differential:'三轮差速',front_steer:'四轮舵机 / 电磁门'};
const FRAME_PAGES = {
  simulation:{key:'simulation',path:'/',page:'simulation'},
  code:{key:'simulation',path:'/',page:'code'},
  hardware:{key:'hardware',path:'/hardware.html',page:'hardware'},
  replay:{key:'replay',path:'/replay.html',page:'replay'},
  market:{key:'market',path:'/plugins/marketplace.html',page:'market'},
  plugins:{key:'market',path:'/plugins/marketplace.html',page:'market'}
};

export async function mount(ctx) {
  const root=ctx.element;
  const containers=document.createElement('div');containers.className='workbench-frames';
  const notice=document.createElement('p');notice.className='workbench-notice';notice.setAttribute('role','status');
  root.append(containers,notice);
  const status=document.querySelector('[data-workbench-status]');
  const secondary=document.querySelector('[data-secondary-nav]');
  const vehicles=document.querySelector('[data-vehicle-options]');
  const advancedTitle=document.querySelector('[data-advanced-title]');
  const frames=new Map();
  let endpoint=null,origin=null,currentRoute='simulation',currentSection='run',selectedModel=null,closed=false;
  const health={ready:false,activePage:'simulation',activeRoute:'simulation',section:'run',running:false,model:null,pending:0,features:[]};
  window.__gatecarWorkbench=health;
  const message=text=>{if(status)status.textContent=text;};
  ctx.listen(window,'pagehide',()=>{navigator.sendBeacon('/api/commands/pause',new Blob(['{}'],{type:'application/json'}));});

  function flush(record) {
    if(!record.ready||closed)return;
    while(record.queue.length)record.frame.contentWindow?.postMessage(record.queue.shift(),origin);
    health.pending=[...frames.values()].reduce((sum,item)=>sum+item.queue.length,0);
  }
  function getFrame(config) {
    let record=frames.get(config.key);
    if(record)return record;
    const frame=document.createElement('iframe');frame.title=config.key==='simulation'?'仿真与代码工作区':config.key==='market'?'插件市场':config.key==='hardware'?'实车调试':'发车回放';
    frame.allow='clipboard-read; clipboard-write; fullscreen';frame.allowFullscreen=true;
    frame.dataset.workbenchPage=config.key;frame.hidden=true;frame.src=new URL(config.path,endpoint).href;
    record={frame,ready:false,queue:[]};frames.set(config.key,record);containers.append(frame);
    ctx.listen(frame,'load',()=>{
      // Simulation readiness includes its asynchronous controller/editor boot.
      if(config.key!=='simulation'){
        record.ready=true;flush(record);
        if(document.body.dataset.workbenchView==='workbench'&&FRAME_PAGES[currentRoute]?.key===config.key)message('');
      }
    });
    return record;
  }
  function send(record,payload) {
    record.queue.push({type:'gatecar:workbench',...payload});
    health.pending=[...frames.values()].reduce((sum,item)=>sum+item.queue.length,0);flush(record);
  }
  function renderVehicles(model) {
    selectedModel=model||selectedModel;health.model=selectedModel;
    for(const button of vehicles?.querySelectorAll('button[data-model]')||[])button.setAttribute('aria-pressed',String(button.dataset.model===selectedModel));
  }
  function renderNavigation() {
    document.body.dataset.workbenchView=currentRoute==='settings'?currentSection:currentRoute==='replay'&&currentSection==='diagnostic'?'diagnostic':'workbench';
    for(const button of document.querySelectorAll('.primary-nav [data-route]'))button.setAttribute('aria-current',button.dataset.route===currentRoute?'page':'false');
    if(secondary){
      secondary.replaceChildren();
      secondary.hidden=SECTIONS[currentRoute].length===1;
      for(const [label,section] of secondary.hidden?[]:SECTIONS[currentRoute]){
        const button=document.createElement('button');button.type='button';button.textContent=label;button.dataset.section=section;
        button.setAttribute('aria-current',section===currentSection?'page':'false');secondary.append(button);
      }
    }
    if(advancedTitle){
      advancedTitle.hidden=currentSection==='updates';
      advancedTitle.textContent=currentSection==='diagnostic'?'诊断回放':'服务与执行链';
    }
    ctx.emit('workbench.visibility',{route:currentRoute,section:currentSection});
  }
  function navigate(route='simulation',section=null,{remember=true}={}) {
    if(!Object.hasOwn(SECTIONS,route))route='simulation';
    // Keep bookmarks from the earlier overlapping marketplace menus usable.
    if(route==='market'&&section==='installed'){route='plugins';remember=true;}
    if(route==='plugins'&&section==='sources'){route='market';remember=true;}
    ctx.emit('playback.stop',{});
    currentRoute=route;currentSection=SECTIONS[route].some(item=>item[1]===section)?section:SECTIONS[route][0][1];
    health.activeRoute=route;health.activePage=FRAME_PAGES[route]?.page||'settings';health.section=currentSection;renderNavigation();
    if(remember)history.replaceState(null,'','#'+route+'/'+currentSection);
    for(const record of frames.values())record.frame.hidden=true;
    if(route==='settings'||(route==='replay'&&currentSection==='diagnostic')){
      if(frames.has('simulation'))send(frames.get('simulation'),{action:'pause'});
      message(currentSection==='updates'?'':currentSection==='diagnostic'?'诊断回放 · 查看当前会话的状态帧':'高级服务面板 · 与完整工作台共用当前会话');return;
    }
    if(!endpoint){message('完整工作台服务不可用；可在设置中检查服务配置。');return;}
    const config=FRAME_PAGES[route],record=getFrame(config);record.frame.hidden=false;
    if(config.key==='market')record.frame.title=route==='plugins'?'插件管理':'插件市场';
    if(config.key!=='simulation'&&frames.has('simulation'))send(frames.get('simulation'),{action:'pause'});
    send(record,{action:'navigate',page:config.page,...(!['run','code','hardware','replay'].includes(currentSection)?{section:currentSection}:{})});
    message(record.ready?'':'正在载入'+record.frame.title+'…');
  }
  function chooseVehicle(model) {
    if(!endpoint)return;
    navigate('simulation','vehicle');send(getFrame(FRAME_PAGES.simulation),{action:'vehicle',model});
    message('正在切换到'+(MODEL_NAMES[model]||model)+'…');
  }
  const primary=document.querySelector('.primary-nav');
  if(primary)ctx.listen(primary,'click',event=>{const button=event.target.closest('button[data-route]');if(button)navigate(button.dataset.route);});
  if(secondary)ctx.listen(secondary,'click',event=>{const button=event.target.closest('button[data-section]');if(button)navigate(currentRoute,button.dataset.section);});
  if(vehicles)ctx.listen(vehicles,'click',event=>{const button=event.target.closest('button[data-model]');if(button)chooseVehicle(button.dataset.model);});
  ctx.subscribe('workbench.navigate',value=>navigate(value?.route||'simulation',value?.section));
  ctx.subscribe('workbench.vehicle',value=>{if(value?.model)chooseVehicle(value.model);});
  ctx.subscribe('scene.changed',()=>{
    if(endpoint&&!closed)send(getFrame(FRAME_PAGES.simulation),{action:'scene'});
  });
  ctx.listen(window,'hashchange',()=>{const [route,section]=location.hash.slice(1).split('/');navigate(route,section,{remember:false});});
  ctx.listen(window,'message',event=>{
    if(closed||event.origin!==origin)return;
    const match=[...frames.entries()].find(([,record])=>event.source===record.frame.contentWindow);if(!match)return;
    const [key,record]=match,data=event.data;if(!data||typeof data!=='object')return;
    if(data.type==='gatecar:workbench-state'&&key==='simulation'){
      if(data.ready){record.ready=true;health.ready=true;flush(record);}
      health.running=Boolean(data.running);
      if(data.state){renderVehicles(data.state.drive_model||data.state.config?.drive_model);health.state=data.state;ctx.emit('workbench.state',data.state);}
      if(['simulation','code'].includes(currentRoute))message(data.running?'仿真运行中':'');
    }else if(data.type==='gatecar:navigate'&&!record.frame.hidden)navigate(data.route,data.section);
  });
  ctx.cleanup(()=>{
    // Pause through the application command port even after this registration
    // is invalidated; this cleanup request must survive its AbortSignal.
    void fetch('/api/commands/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',keepalive:true}).catch(()=>{});
    closed=true;health.ready=false;health.pending=0;
    for(const record of frames.values()){record.queue.length=0;record.frame.remove();}frames.clear();
    if(window.__gatecarWorkbench===health)window.__gatecarWorkbench={ready:false,activePage:null};
    if(vehicles)vehicles.replaceChildren();if(secondary)secondary.replaceChildren();
  });
  try{
    const catalog=await ctx.get('/api/catalog');endpoint=catalog.workbench?.endpoint;health.features=catalog.workbench?.features||[];
    if(endpoint){
      const url=new URL(endpoint);
      if(url.protocol!=='http:'||!['127.0.0.1','localhost','[::1]'].includes(url.hostname))throw Error('完整工作台地址必须是本机 HTTP 服务');
      origin=url.origin;endpoint=origin+'/';
    }
    if(vehicles){
      vehicles.replaceChildren();
      for(const row of catalog.engines||[]){
        const model=row.capabilities?.engine,button=document.createElement('button');button.type='button';button.dataset.model=model||row.service;
        button.textContent=MODEL_NAMES[model]||row.name||row.service;button.setAttribute('aria-pressed',String(row.service===catalog.engine));vehicles.append(button);
        if(row.service===catalog.engine)renderVehicles(model||row.service);
      }
    }
    if(!endpoint){notice.textContent='当前组合未启用完整工作台服务。请在“设置 → 服务与执行链”检查配置。';health.error='workbench service unavailable';}
    const [route,section]=location.hash.slice(1).split('/');navigate(route||'simulation',section,{remember:false});
  }catch(error){
    if(error.name==='AbortError')return;
    notice.textContent='工作台载入失败：'+error.message;health.error=error.message;message('');
  }
}
