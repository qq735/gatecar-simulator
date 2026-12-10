function node(tag,text='') {
  const element=document.createElement(tag);
  element.textContent=text;
  return element;
}

const STATUS={
  idle:'尚未检查更新', checking:'正在检查更新…', available:'有新版本可用',
  current:'已是最新版本', downloading:'正在下载更新…', ready:'更新包已校验',
  cancelled:'更新已取消', error:'更新失败', installing:'正在退出并安装…',
  disabled:'当前组合未启用应用更新'
};
const BUSY=new Set(['checking','downloading','installing']);

export function createUpdatePanel({read,perform,filePath,checkOnStartup=true}) {
  const element=node('section');
  element.className='app-update';
  const version=node('h2'), status=node('p'), progress=node('progress'), actions=node('nav');
  status.setAttribute('aria-label','应用更新状态');
  status.setAttribute('role','status');
  progress.setAttribute('aria-label','应用更新下载进度');
  const primary=node('button'), cancel=node('button','取消'), recheck=node('button','重新检查'), file=node('a','保存更新包');
  primary.type=cancel.type=recheck.type='button';
  file.href=filePath; file.download='';
  actions.append(primary,cancel,recheck,file);
  const preference=node('label'), auto=node('input');
  auto.type='checkbox'; preference.append(auto,'启动时检查更新');
  const notes=node('details'), body=node('p'), release=node('a','查看发布页');
  release.target='_blank'; release.rel='noopener noreferrer';
  body.style.whiteSpace='pre-wrap';
  notes.append(node('summary','更新说明'),body,release);
  const error=node('p'), lastInstall=node('p');
  error.setAttribute('role','alert');
  element.append(version,status,progress,actions,preference,notes,lastInstall,error);
  let state=null, operation=null, timer=null, generation=0, closed=false, initial=true;
  let primaryAction=null, problem='';
  const supports=name=>!Array.isArray(state?.actions)||state.actions.includes(name);

  function draw() {
    const phase=state?.status;
    const hasOffer=state?.latest_version && state.latest_version!==state.current_version;
    version.textContent=state?.current_version?'当前版本 '+state.current_version:'应用更新';
    const showLatest=hasOffer && ['available','downloading','ready','installing'].includes(phase);
    const total=Number(state?.total);
    let detail=STATUS[phase]||state?.message||(state?'更新服务已连接':'正在读取版本…');
    if(showLatest)detail+=' · '+state.latest_version;
    if(phase==='downloading'&&total>0)detail+=' · '+Math.round(100*state.downloaded/total)+'%';
    if(phase==='ready'&&!state.can_install&&supports('file')&&state.package?.endsWith('.zip'))
      detail+='。请保存更新包并解压到新目录。';
    if(BUSY.has(phase)&&state?.message)detail=state.message;
    status.textContent=detail;
    progress.hidden=phase!=='downloading';
    progress.max=total>0?total:1;
    if(total>0)progress.value=state.downloaded||0;else progress.removeAttribute('value');

    primaryAction=null;
    if(!state && problem)primaryAction=['refresh','重试'];
    else if(phase==='ready'&&state.can_install&&supports('install'))primaryAction=['install','退出并安装更新'];
    else if((phase==='available'||(state?.retry_action==='download'&&state.can_download!==false
                                  &&['cancelled','error'].includes(phase)))&&supports('download'))
      primaryAction=['download',phase==='error'?'重试下载':'下载更新'];
    else if(state && phase!=='disabled' && phase!=='ready' && !BUSY.has(phase) && supports('check'))
      primaryAction=['check','检查更新'];
    primary.hidden=!primaryAction;
    if(primaryAction)primary.textContent=primaryAction[1];
    primary.disabled=Boolean(operation);
    cancel.hidden=!['checking','downloading'].includes(phase)||!supports('cancel');
    cancel.disabled=Boolean(operation);
    recheck.hidden=!(primaryAction?.[0]==='download'&&['cancelled','error'].includes(phase)&&supports('check'));
    recheck.disabled=Boolean(operation);
    file.hidden=phase!=='ready'||!supports('file');
    if(!file.hidden)file.download=state.package||'';
    actions.hidden=primary.hidden&&cancel.hidden&&recheck.hidden&&file.hidden;
    preference.hidden=typeof state?.auto_check!=='boolean'||!supports('settings');
    auto.checked=state?.auto_check===true;
    auto.disabled=Boolean(operation)||BUSY.has(phase);
    body.textContent=state?.notes||'';
    let url=null;
    try{const candidate=new URL(state?.release_url);if(['https:','http:'].includes(candidate.protocol))url=candidate.href;}catch{}
    if(url)release.href=url;else release.removeAttribute('href');
    release.hidden=!url; notes.hidden=!body.textContent&&!url;
    const prior=state?.last_install;
    const results={installed:'已成功安装','rolled-back':'启动失败，已回滚','rollback-failed':'回滚失败',error:'未完成安装'};
    lastInstall.textContent=prior?.status?'上次安装'+(prior.version?' '+prior.version:'')+'：'+(results[prior.status]||prior.message||prior.status):'';
    lastInstall.hidden=!lastInstall.textContent;
    error.textContent=problem||state?.error||'';
    error.hidden=!error.textContent;
  }

  function schedule() {
    clearTimeout(timer);
    if(!closed&&BUSY.has(state?.status))timer=setTimeout(refresh,650);
  }
  async function refresh() {
    if(closed||operation)return;
    const round=++generation;
    try{
      const next=await read();
      if(closed||round!==generation)return;
      state=next; problem=''; draw(); schedule();
      if(initial){
        initial=false;
        if(checkOnStartup&&state.auto_check&&state.status==='idle'&&supports('check'))await act('check');
      }
    }catch(e){
      if(closed||round!==generation||e.name==='AbortError')return;
      problem=e.message; draw(); schedule();
    }
  }
  async function act(name,args={}) {
    if(closed||operation)return;
    operation=name; ++generation; clearTimeout(timer); problem=''; draw();
    try{
      await perform(name,args);
      if(closed)return;
      operation=null; await refresh();
    }catch(e){
      operation=null;
      if(closed||e.name==='AbortError')return;
      problem=e.message; draw(); schedule();
    }
  }
  primary.onclick=()=>{
    const name=primaryAction?.[0];
    if(name==='refresh')return void refresh();
    if(name==='install'&&!window.confirm('退出 GateCar 并安装更新？现有程序将保留备份。'))return;
    if(name)void act(name);
  };
  cancel.onclick=()=>void act('cancel');
  recheck.onclick=()=>void act('check');
  auto.onchange=()=>void act('settings',{auto_check:auto.checked});
  draw();
  return {element,refresh,close(){closed=true;clearTimeout(timer);}};
}

// The standalone V1 page uses the same state display through its own routes.
export function createUpdateUI(api) {
  const panel=createUpdatePanel({
    read:()=>api('/api/plugin-updates'),
    perform:(name,args)=>api('/api/plugin-updates/'+name,args),
    filePath:'/api/plugin-updates/file',
    checkOnStartup:!document.body.dataset.pluginHostOrigin
  });
  panel.element.classList.add('sensor-pipeline');
  return panel;
}
