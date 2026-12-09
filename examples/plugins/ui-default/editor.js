export async function mount(ctx) {
  const title=document.createElement('h2');title.textContent='控制器编辑器';
  const language=document.createElement('select');language.setAttribute('aria-label','控制器语言');language.add(new Option('Python','python'));language.add(new Option('C/C++ 工作区文件 JSON','workspace'));
  const source=document.createElement('textarea');source.setAttribute('aria-label','控制器源码');source.style.minHeight='260px';source.spellcheck=false;
  const status=document.createElement('output');status.setAttribute('aria-live','polite');
  const state=await ctx.get('/api/state');
  let model=state.engine?.drive_model || state.engine?.config?.drive_model || 'differential';
  const sample=()=>model==='front_steer' ? "def step(sensors, state):\n    return {'speed_m_s': .2, 'steer_deg': 0, 'enabled': True}\n" : "def step(sensors, state):\n    return {'left_speed_m_s': .2, 'right_speed_m_s': .2, 'enabled': True}\n";
  const draftKey=()=>'gatecar-v2-editor-'+model;
  let python=sample(),workspace='[{"path":"controller.c","text":"/* Paste workspace files here */"}]';
  try{const draft=JSON.parse(localStorage.getItem(draftKey())||'null');if(draft){python=draft.python||sample();workspace=draft.workspace||workspace;language.value=draft.language||'python';}}catch{}
  source.value=language.value==='python'?python:workspace;
  const remember=()=>{if(language.value==='python')python=source.value;else workspace=source.value;try{localStorage.setItem(draftKey(),JSON.stringify({python,workspace,language:language.value}));}catch{}};
  ctx.listen(source,'input',remember);
  ctx.listen(language,'change',()=>{source.value=language.value==='python'?python:workspace;remember();});
  const navigation=document.createElement('nav');
  function action(label,fn){const button=document.createElement('button');button.type='button';button.textContent=label;ctx.listen(button,'click',async()=>{button.disabled=true;status.textContent='';try{await fn();}catch(e){if(e.name!=='AbortError')status.textContent=e.message;}finally{button.disabled=false;}});navigation.append(button);}
  action('载入控制器并复位',async()=>{
    remember(); const args=language.value==='python'?{language:'python',source:source.value}:{language:'workspace',files:JSON.parse(source.value)};
    await ctx.command('load_controller',args);status.textContent='控制器已载入；可回到运行控制执行。';
  });
  action('载入示例',()=>{language.value='python';source.value=sample();remember();});
  const help=document.createElement('p');help.textContent='Python 使用 step(sensors, state) 接口；C/C++ 工作区输入 [{path,text}] 文件数组。源码只在明确载入后执行。';
  ctx.element.append(title,language,help,source,navigation,status);
  ctx.subscribe('state',value=>{
    const next=value.engine?.drive_model||value.engine?.config?.drive_model;
    if(next&&next!==model){remember();model=next;python=sample();language.value='python';source.value=python;status.textContent='已切换车型，显示对应控制接口示例。';}
  });
}
