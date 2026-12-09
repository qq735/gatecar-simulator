function node(tag,text){const element=document.createElement(tag);element.textContent=text;return element;}

export function renderControllers(root,state,act,api,refresh){
  const section=document.createElement('section');section.className='sensor-pipeline';section.setAttribute('aria-label','控制器插件');
  section.append(node('h3','控制器插件'),node('p',state.current?'当前：'+state.current.name+' · '+state.current.plugin_version:'尚未选择控制器插件，可继续使用代码导入。'));
  const select=document.createElement('select');select.setAttribute('aria-label','选择控制器插件');select.add(new Option('选择算法',''));
  for(const row of state.controllers){const option=new Option(row.name+(row.error?' · '+row.error:''),row.service);option.disabled=!row.compatible;select.add(option);}
  const parameters=document.createElement('div');
  let values={};
  function fields(){
    parameters.replaceChildren();values={};
    const row=state.controllers.find(row=>row.service===select.value);
    for(const [name,spec] of Object.entries(row?.parameters||{})){
      const label=node('label',name+' '),input=document.createElement('input');input.type='number';input.required=true;
      input.min=spec.min;input.max=spec.max;input.step=spec.type==='integer'?'1':'any';
      input.value=state.selection?.service===row.service?state.selection.parameters?.[name]??spec.default:spec.default;
      values[name]=input.valueAsNumber;input.oninput=()=>values[name]=input.valueAsNumber;
      input.setAttribute('aria-label',row.name+' '+name);label.append(input);parameters.append(label);
    }
  }
  select.onchange=fields;
  if(state.selection)select.value=state.selection.service;
  fields();
  const load=node('button','载入控制器并复位');load.type='button';load.onclick=()=>{
    if(!select.value)return;
    for(const input of parameters.querySelectorAll('input'))if(!input.reportValidity())return;
    void act(async()=>{await api('/api/plugin-controllers/select',{service:select.value,parameters:values});await refresh();});
  };
  const clear=node('button','停用当前控制器');clear.type='button';clear.disabled=!state.selection;
  clear.onclick=()=>act(async()=>{await api('/api/plugin-controllers/clear',{});await refresh();});
  section.append(select,parameters,load,clear);
  if(state.notice)section.append(node('p',state.notice));
  root.append(section);
}
