export async function mount(ctx) {
  const title=document.createElement('h2');title.textContent='运行回放';
  const navigation=document.createElement('nav');
  const runs=document.createElement('select');runs.setAttribute('aria-label','回放记录');runs.style.maxWidth='100%';
  const timeline=document.createElement('input');timeline.type='range';timeline.min='0';timeline.max='0';timeline.step='1';timeline.value='0';timeline.style.width='100%';timeline.setAttribute('aria-label','回放时间轴');timeline.disabled=true;
  const stamp=document.createElement('output');stamp.setAttribute('aria-label','回放时间');
  const error=document.createElement('p');error.setAttribute('role','status');
  let recording=null, playing=false, pointer=0;
  const frames=()=>recording?.frames || [];
  const show=index=>{
    pointer=Math.max(0,Math.min(frames().length-1,index));
    timeline.value=String(pointer);
    const frame=frames()[pointer];if(!frame)return;
    stamp.textContent=`回放 ${Number(frame.time_s||0).toFixed(3)} s · ${pointer+1}/${frames().length}`;
    ctx.emit('time.scrub',{time_s:frame.time_s,frame});
  };
  async function load(){
    if(!runs.value)return;
    playing=false; recording=await ctx.command('replays',{action:'get',id:runs.value});
    timeline.max=String(Math.max(0,frames().length-1));timeline.disabled=!frames().length;show(0);
  }
  async function refresh(preferred){
    const data=await ctx.get('/api/replays');runs.replaceChildren();
    for(const run of data.runs||[]){const item=new Option(run.title||run.id,run.id);runs.add(item);}
    if(preferred)runs.value=preferred;
    if(runs.value)await load();else error.textContent='暂无已保存的运行。';
  }
  function action(text,callback){const button=document.createElement('button');button.type='button';button.textContent=text;ctx.listen(button,'click',async()=>{button.disabled=true;error.textContent='';try{await callback();}catch(e){if(e.name!=='AbortError')error.textContent=e.message;}finally{button.disabled=false;}});navigation.append(button);return button;}
  action('保存本次回放',async()=>{const item=await ctx.command('replays',{action:'save',title:'运行 '+new Date().toLocaleTimeString()});await refresh(item.id);});
  action('刷新回放',()=>refresh());
  const play=action('播放回放',()=>{playing=!playing;play.textContent=playing?'暂停回放':'播放回放';if(playing&&pointer>=frames().length-1)show(0);});
  action('前一帧',()=>{playing=false;show(pointer-1);});action('后一帧',()=>{playing=false;show(pointer+1);});
  ctx.listen(runs,'change',()=>load().catch(e=>error.textContent=e.message));
  ctx.listen(timeline,'input',()=>{playing=false;show(Number(timeline.value));});
  ctx.interval(()=>{if(!playing)return;if(pointer>=frames().length-1){playing=false;play.textContent='播放回放';return;}show(pointer+1);},50);
  ctx.subscribe('playback.stop',()=>{playing=false;play.textContent='播放回放';});
  ctx.element.append(title,navigation,runs,timeline,stamp,error);
  await refresh();
}
