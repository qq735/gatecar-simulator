import { createExtensionUI } from './plugin-extension-ui.js';

export function createPluginUI(options) {
  const {api,refresh}=options;
  const extensions=createExtensionUI({...options,getState:()=>api('/api/plugin-state')});
  const root=document.getElementById('pluginList'),status=document.getElementById('pluginStatus');
  async function reload(){
    const [host,library]=await Promise.all([api('/api/plugins/host/v1'),api('/api/scenario-library')]);
    root.replaceChildren();
    const rows=host.plugins||[];
    for(const item of rows){
      const line=document.createElement('p'),button=document.createElement('button');
      line.append(document.createTextNode(item.name+' · '+item.status+' '));
      const enabled=item.enabled;button.textContent=enabled?'停用':'启用';
      button.onclick=()=>act(async()=>{await api('/api/plugins/host/v1/'+(enabled?'disable':'enable'),{id:item.id});});
      line.append(button);root.append(line);
    }
    for(const item of library.plugins||[]){
      if(item.kind!=='track')continue;
      const button=document.createElement('button');button.textContent='载入赛道：'+item.name;
      button.onclick=()=>act(async()=>{await api('/api/plugin-launch',{id:item.id});await refresh();});root.append(button);
    }
    status.textContent=rows.length?'已安装 '+rows.length+' 个代码插件':'从插件市场安装 ZIP 或本机目录。';
    await extensions.refresh();
  }
  async function act(fn){try{await fn();await reload();}catch(error){status.textContent=error.message;}}
  return {refresh:reload};
}
