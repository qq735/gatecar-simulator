import { createExtensionUI } from './plugin-extension-ui.js';
import { renderSensors } from './sensor-pipeline-ui.js';
import { renderControllers } from './controller-ui.js';
import { createUpdateUI } from './update-ui.js';

export function createPluginUI(options) {
  const {api,refresh,mutate=task=>task()}=options;
  const extensions=createExtensionUI({...options,getState:()=>api('/api/plugin-state')});
  const inWorkbench=window.parent!==window && Boolean(document.body.dataset.pluginHostOrigin);
  const updates=inWorkbench?null:createUpdateUI(api);
  const root=document.getElementById('pluginList'),status=document.getElementById('pluginStatus');
  const sensorRoot=document.getElementById('sensorPluginList')||root;
  const sensorStatus=document.getElementById('sensorPluginStatus')||status;
  async function reload(){
    const [host,library,scenes,sensors,controllers]=await Promise.all([api('/api/plugins/host/v1'),api('/api/scenario-library'),api('/api/plugin-scenes'),api('/api/plugin-sensors'),api('/api/plugin-controllers')]);
    root.replaceChildren();
    if(sensorRoot!==root){sensorRoot.replaceChildren();sensorStatus.textContent='';}
    const rows=host.plugins||[];
    for(const item of rows){
      const line=document.createElement('p'),button=document.createElement('button');
      line.append(document.createTextNode(item.name+' · '+item.status+' '));
      const enabled=item.enabled;button.textContent=enabled?'停用':'启用';
      button.onclick=()=>act(async()=>{await api('/api/plugins/host/v1/'+(enabled?'disable':'enable'),{id:item.id});await refresh();});
      line.append(button);root.append(line);
      if(item.compatibility_errors?.length)line.append(document.createTextNode(' · '+item.compatibility_errors.join('；')));
    }
    for(const scene of scenes.scenes){
      const line=document.createElement('p'),button=document.createElement('button');
      button.textContent=(scene.selected?'当前场地：':'载入场地：')+scene.name;
      button.disabled=!scene.compatible||scene.selected;
      button.onclick=()=>act(async()=>{await api('/api/plugin-scenes/select',{service:scene.service});await refresh();});
      line.append(button,document.createTextNode(' · '+scene.provider));
      if(scene.error)line.append(document.createTextNode(' · '+scene.error));
      if(scene.warnings?.length)line.append(document.createTextNode(' · '+scene.warnings.join('；')));
      root.append(line);
    }
    for(const item of library.plugins||[]){
      if(!['track','map'].includes(item.kind))continue;
      const button=document.createElement('button');button.textContent='载入'+(item.kind==='map'?'场地':'赛道')+'：'+item.name;
      button.onclick=()=>act(async()=>{await api('/api/plugin-launch',{id:item.id});await refresh();});root.append(button);
    }
    const restore=document.createElement('button');restore.textContent='恢复内置场地';
    restore.onclick=()=>act(async()=>{await api('/api/plugin-unload',{});await refresh();});root.append(restore);
    status.textContent=rows.length?'已安装 '+rows.length+' 个代码插件':'从插件市场安装 ZIP 或本机目录。';
    if(scenes.notice)status.textContent+=' '+scenes.notice;
    renderSensors(sensorRoot,sensors,fn=>act(fn,sensorStatus),api,refresh);
    renderControllers(root,controllers,act,api,refresh);
    if(updates){root.append(updates.element);await updates.refresh();}
    await extensions.refresh();
  }
  async function act(fn,feedback=status){try{await mutate(async()=>{await fn();await reload();});}catch(error){feedback.textContent=error.message;}}
  return {refresh:reload};
}
