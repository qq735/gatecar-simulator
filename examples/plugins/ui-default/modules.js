export async function mount(ctx) {
  const title=document.createElement('h2');title.textContent='插件模块';
  const engine=document.createElement('select');engine.setAttribute('aria-label','车型引擎');
  const form=document.createElement('div');
  const fields={};
  for(const [key,label] of [['scene','场地插件'],['controller','控制器插件']]){
    const field=document.createElement('label');field.textContent=label;
    const select=document.createElement('select');select.setAttribute('aria-label',label);field.append(select);form.append(field);fields[key]=select;
  }
  const chains=document.createElement('textarea');chains.setAttribute('aria-label','传感器处理链配置');chains.value='[]';
  const devices=document.createElement('textarea');devices.setAttribute('aria-label','传感器设备配置');devices.value='[]';
  const configuration=document.createElement('textarea');configuration.setAttribute('aria-label','仿真参数配置');configuration.value='{}';
  const options=document.createElement('pre');options.setAttribute('aria-label','可用插件能力');
  const status=document.createElement('output');
  let catalog;
  async function refresh(){
    catalog=await ctx.get('/api/catalog');
    engine.replaceChildren();for(const row of catalog.engines||[])engine.add(new Option(row.name||row.service,row.service));engine.value=catalog.engine||(catalog.engines||[])[0]?.service||'';
    for(const [key,list] of [['scene',catalog.scenes],['controller',catalog.controllers]]){
      fields[key].replaceChildren(new Option('内置 / 不选择',''));
      for(const row of list||[])fields[key].add(new Option(row.name||row.service,row.service));
      fields[key].value=key==='scene'?(catalog.selected?.scene||''):(catalog.selected?.controller?.service||'');
    }
    chains.value=JSON.stringify(catalog.selected?.processors||[],null,2);
    devices.value=JSON.stringify(catalog.selected?.devices||[],null,2);
    configuration.value=JSON.stringify(catalog.config||{},null,2);
    options.textContent=JSON.stringify({processors:catalog.processors||[],devices:catalog.devices||[]},null,2);
  }
  const navigation=document.createElement('nav');
  function action(text,fn){const button=document.createElement('button');button.type='button';button.textContent=text;ctx.listen(button,'click',async()=>{button.disabled=true;status.textContent='';try{await fn();}catch(e){if(e.name!=='AbortError')status.textContent=e.message;}finally{button.disabled=false;}});navigation.append(button);}
  action('应用模块并复位',async()=>{
    const services={scene:fields.scene.value||null,controller:fields.controller.value?{service:fields.controller.value,parameters:{}}:null,processors:JSON.parse(chains.value),devices:JSON.parse(devices.value)};
    const config=JSON.parse(configuration.value);
    if(engine.value!==catalog.engine){config.python_source=null;config.workspace_files=null;config.mode='demo';}
    await ctx.command('configure',{engine:engine.value,services,config});ctx.emit('scene.changed',await ctx.get('/api/track'));await refresh();status.textContent='模块已应用并复位。';
  });
  action('刷新插件模块',refresh);
  const chainLabel=document.createElement('p');chainLabel.textContent='处理链 JSON（service、parameters）';
  const deviceLabel=document.createElement('p');deviceLabel.textContent='设备 JSON（service、parameters）';
  const configLabel=document.createElement('p');configLabel.textContent='仿真参数 JSON（模式、种子及车型参数）';
  ctx.element.append(title,engine,form,chainLabel,chains,deviceLabel,devices,configLabel,configuration,navigation,status,options);
  await refresh();
}
