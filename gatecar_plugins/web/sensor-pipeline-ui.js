function node(tag,text){const element=document.createElement(tag);element.textContent=text;return element;}

export function renderSensors(root,initial,act,api,refresh){
  const section=document.createElement('section');section.className='sensor-pipeline';section.setAttribute('aria-label','传感器处理链');root.append(section);
  let state=initial,draft=structuredClone(initial.selection);
  function button(label,handler){const element=node('button',label);element.type='button';element.onclick=handler;return element;}
  function draw(){
    section.replaceChildren(node('h3','传感器处理链'));
    section.append(node('p','按列表顺序处理。应用、停用或重载后暂停并复位，需重新选择控制模式。'));
    const select=document.createElement('select');select.setAttribute('aria-label','添加传感器处理器');
    select.add(new Option('选择处理器',''));
    for(const processor of state.processors){
      const option=new Option(processor.name+(processor.error?' · '+processor.error:''),processor.service);
      option.disabled=!processor.compatible||draft.some(row=>row.service===processor.service);select.add(option);
    }
    section.append(select,button('添加处理器',()=>{
      const offer=state.processors.find(row=>row.service===select.value);
      if(!offer||!offer.compatible||draft.some(row=>row.service===offer.service))return;
      draft.push({service:offer.service,parameters:Object.fromEntries(Object.entries(offer.parameters).map(([name,field])=>[name,field.default]))});draw();
    }));
    draft.forEach((choice,index)=>{
      const offer=state.processors.find(row=>row.service===choice.service);
      const box=document.createElement('fieldset');box.append(node('legend',(index+1)+'. '+(offer?.name||choice.service)));
      for(const [key,field] of Object.entries(offer?.parameters||{})){
        const label=node('label',key+' '),input=document.createElement('input');input.type='number';
        input.min=field.min;input.max=field.max;input.step=field.type==='integer'?'1':'any';input.required=true;
        input.value=choice.parameters?.[key]??field.default;input.setAttribute('aria-label',(offer?.name||choice.service)+' '+key);
        input.oninput=()=>{choice.parameters??={};choice.parameters[key]=input.valueAsNumber;};
        label.append(input);box.append(label);
      }
      const up=button('上移',()=>{[draft[index-1],draft[index]]=[draft[index],draft[index-1]];draw();});up.disabled=index===0;
      const down=button('下移',()=>{[draft[index+1],draft[index]]=[draft[index],draft[index+1]];draw();});down.disabled=index===draft.length-1;
      box.append(up,down,button('移除',()=>{draft.splice(index,1);draw();}));section.append(box);
    });
    section.append(button('应用处理链并复位',()=>{
      for(const input of section.querySelectorAll('input'))if(!input.reportValidity())return;
      void act(async()=>{await api('/api/plugin-sensors/configure',{chain:draft});await refresh();});
    }),button('刷新传感器诊断',async()=>{
      try{state=await api('/api/plugin-sensors');draw();}catch(error){section.append(node('p',error.message));}
    }));
    for(const row of state.stages)section.append(node('p',row.service+' · 已交付 '+row.delivered+' · 最近延迟 '+(row.delay_s*1000).toFixed(1)+' ms'));
    for(const [name,sample] of Object.entries(state.latest))section.append(node('p',name+' · 采样 '+sample.sampled_at_s.toFixed(3)+' s · 交付 '+sample.delivered_at_s.toFixed(3)+' s · '+(sample.fresh?'本次有有效交付':'保持上次读数')));
    if(state.error)section.append(node('p','处理错误：'+state.error));
    if(state.notice)section.append(node('p',state.notice));
  }
  draw();
}
