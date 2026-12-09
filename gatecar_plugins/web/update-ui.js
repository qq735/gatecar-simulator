function node(tag,text){const element=document.createElement(tag);element.textContent=text;return element;}

export function createUpdateUI(api){
  const element=document.createElement('section');element.className='sensor-pipeline';element.setAttribute('aria-label','应用更新');
  let timer=null,automatic=false,state=null;
  const labels={idle:'可检查正式版本',checking:'正在检查…',available:'发现新版本',current:'已是最新正式版本',downloading:'正在下载…',ready:'下载校验完成',cancelled:'已取消',error:'更新失败',installing:'正在退出并安装…'};
  async function action(name){try{state=await api('/api/plugin-updates/'+name,{});draw();schedule();}catch(error){element.append(node('p',error.message));}}
  function button(text,callback,disabled=false){const result=node('button',text);result.type='button';result.disabled=disabled;result.onclick=callback;return result;}
  function schedule(){clearTimeout(timer);if(['checking','downloading','installing'].includes(state?.status))timer=setTimeout(()=>void refresh(),600);}
  function draw(){
    element.replaceChildren(node('h3','应用更新'),node('p','当前版本 '+state.current_version+' · '+(labels[state.status]||state.status)));
    const busy=['checking','downloading','installing'].includes(state.status);
    const label=node('label','启动时检查正式更新 '),toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=state.auto_check;
    toggle.onchange=async()=>{try{state=await api('/api/plugin-updates/settings',{auto_check:toggle.checked});draw();}catch(error){element.append(node('p',error.message));}};
    label.append(toggle);element.append(label,button('检查应用更新',()=>action('check'),busy));
    if(state.latest_version)element.append(node('p','最新正式版本 '+state.latest_version));
    if(state.notes){const details=document.createElement('details');details.append(node('summary','更新说明'),node('p',state.notes));element.append(details);}
    if(state.release_url){const link=node('a','查看正式发布页');link.href=state.release_url;link.target='_blank';link.rel='noopener';element.append(link);}
    if(['available','cancelled','error','ready'].includes(state.status)&&state.latest_version&&state.latest_version!==state.current_version)
      element.append(button(state.status==='error'?'重试下载':'下载更新包',()=>action('download'),busy));
    if(state.status==='downloading'){
      const progress=document.createElement('progress');progress.max=state.total||1;progress.value=state.downloaded;
      progress.setAttribute('aria-label','应用更新下载进度');element.append(progress,node('p',state.downloaded+' / '+state.total+' 字节'));
    }
    if(['checking','downloading'].includes(state.status))element.append(button('取消更新操作',()=>action('cancel')));
    if(state.status==='ready'){
      const file=node('a','保存已校验的更新包');file.href='/api/plugin-updates/file';file.download=state.package;element.append(file);
      if(state.can_install)element.append(button('退出并安装更新',()=>{
        if(window.confirm('将退出 GateCar 并安装已校验的正式更新。旧程序会保留备份，启动验证失败将回滚。是否继续？'))void action('install');
      }));
      else element.append(node('p','源码版：解压到新目录，按升级指南迁移已有数据；不要覆盖正在运行的目录。'));
    }
    if(state.message)element.append(node('p',state.message));
    if(state.error)element.append(node('p',state.error));
    if(state.last_install?.status)element.append(node('p','上次安装：'+state.last_install.status+' · '+state.last_install.message));
  }
  async function refresh(){
    try{
      state=await api('/api/plugin-updates');draw();schedule();
      if(!automatic){automatic=true;if(state.auto_check&&state.status==='idle')await action('check');}
    }catch(error){element.replaceChildren(node('h3','应用更新'),node('p',error.message));}
  }
  return {element,refresh};
}
