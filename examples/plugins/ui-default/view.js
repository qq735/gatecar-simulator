export async function mount(ctx) {
  const title = document.createElement('h2'); title.textContent = '场地与车辆视图';
  const status = document.createElement('p'); status.setAttribute('aria-live', 'polite');
  const navigation = document.createElement('nav');
  const view3d = document.createElement('div'); view3d.style.cssText = 'width:100%;height:420px;position:relative'; view3d.setAttribute('aria-label', '三维车辆场地');
  const canvas = document.createElement('canvas'); canvas.width = 900; canvas.height = 420; canvas.style.cssText = 'width:100%;height:auto;display:block;background:#e7edf1'; canvas.setAttribute('aria-label', '车辆轨迹');
  let scene, renderer = null, last = null, lastLive = null, config = {}, replay = false;
  let bounds = [0, 0, 9, 5];
  let lastTime = -1;
  const setScene=value=>{
    scene=value;
    const vertices=scene.room?.vertices||scene.route?.points||[];
    if(vertices.length){bounds=[Math.min(...vertices.map(p=>p[0])),Math.min(...vertices.map(p=>p[1])),Math.max(...vertices.map(p=>p[0])),Math.max(...vertices.map(p=>p[1]))];if(bounds[0]===bounds[2])bounds[2]+=1;if(bounds[1]===bounds[3])bounds[3]+=1;}
    renderer?.setTrack(scene);
    if(last)render2D(last);
  };
  const render2D = native => {
    if (!native?.state || !ctx.element.checkVisibility()) return;
    const drawing = canvas.getContext('2d'); const state = native.state;
    drawing.clearRect(0, 0, canvas.width, canvas.height);
    const pad = 22, scale = Math.min((canvas.width-2*pad)/(bounds[2]-bounds[0]), (canvas.height-2*pad)/(bounds[3]-bounds[1]));
    const point = p => [pad+(p[0]-bounds[0])*scale, canvas.height-pad-(p[1]-bounds[1])*scale];
    const stroke = (points, color, width, closed = false) => {
      if (!points?.length) return;
      drawing.beginPath(); points.forEach((p, i) => { const [x,y] = point(p); i ? drawing.lineTo(x,y) : drawing.moveTo(x,y); });
      if (closed) drawing.closePath(); drawing.strokeStyle = color; drawing.lineWidth = width; drawing.stroke();
    };
    const polygon=(points)=>{points.forEach((p,i)=>{const [x,y]=point(p);i?drawing.lineTo(x,y):drawing.moveTo(x,y);});drawing.closePath();};
    if(scene?.room?.vertices){drawing.beginPath();polygon(scene.room.vertices);drawing.fillStyle=scene.background_color||'#374373';drawing.fill();}
    for(const road of scene?.road?.polygons||[]){drawing.beginPath();polygon(road.exterior);for(const hole of road.holes||[])polygon(hole);drawing.fillStyle=scene.road_color||'#fff';drawing.fill('evenodd');}
    stroke(scene?.room?.vertices, '#6d7f8d', 2, true);
    for(const f of scene?.features||[]){
      if(f.collision_only)continue;
      const [x,y]=point(f.centre);drawing.save();drawing.translate(x,y);drawing.rotate(-(f.heading_rad||0));
      drawing.fillStyle=f.color||'#b97849';drawing.strokeStyle=f.color||'#e6a24d';
      if(f.radius_m){drawing.beginPath();drawing.arc(0,0,f.radius_m*scale,0,Math.PI*2);drawing.fill();}
      else if(f.kind==='gate'){drawing.lineWidth=3;drawing.beginPath();drawing.moveTo(0,-f.width_m*scale/2);drawing.lineTo(0,f.width_m*scale/2);drawing.stroke();}
      else if(f.length_m&&f.width_m)drawing.strokeRect(-f.length_m*scale/2,-f.width_m*scale/2,f.length_m*scale,f.width_m*scale);
      drawing.restore();
    }
    stroke(native.trace, '#1679a7', 3);
    const [x,y] = point([state.x_m,state.y_m]);
    drawing.save(); drawing.translate(x,y); drawing.rotate(-state.yaw_deg*Math.PI/180);
    drawing.fillStyle='#b94b24'; drawing.fillRect(-12,-6,24,12); drawing.fillStyle='#fff'; drawing.fillRect(5,-3,5,6); drawing.restore();
    ctx.element.dataset.trajectoryPoints = String(native.trace?.length || 0);
  };
  const display = value => {
    const native = value?.engine || value;
    if (!native?.state) return;
    config = native.config || config;
    last = {...native, config};
    render2D(last);
    if (renderer) renderer.setSnapshot(last);
    status.textContent = `${replay ? '回放' : '实时'} · ${native.state.time_s.toFixed(3)} s · ${native.status || ''}`;
    lastTime = native.state.time_s;
    ctx.element.dataset.displayTime = String(lastTime);
  };
  const button = (text, action) => {
    const button = document.createElement('button'); button.type='button'; button.textContent=text;
    ctx.listen(button,'click',action); navigation.append(button); return button;
  };
  button('三维视图', () => {view3d.hidden=false; canvas.hidden=true;updateVisibility();renderer?.resize();});
  button('轨迹视图', () => {view3d.hidden=true; canvas.hidden=false;updateVisibility();if(last)render2D(last);});
  button('自由视角', () => renderer?.setCameraMode('orbit'));
  button('跟随车辆', () => renderer?.setCameraMode('follow'));
  button('返回实时', () => {replay=false;ctx.emit('playback.stop',{});if(lastLive)ctx.emit('state',lastLive);});
  ctx.element.append(title,navigation,status,view3d,canvas);
  canvas.hidden=true;
  let initializing=false;
  function disposeRenderer(){if(renderer){renderer.dispose();renderer=null;}ctx.element.dataset.viewReady='false';}
  async function updateVisibility(){
    if(ctx.signal.aborted)return;
    if(!ctx.element.checkVisibility()||view3d.hidden){disposeRenderer();return;}
    if(renderer||initializing)return;
    initializing=true;
    try{
      // The normal workbench already owns a 3D viewport. Advanced service
      // panels must not load a second renderer while their slot is hidden.
      const {ThreeView}=await import('./view3d.js');
      setScene(await ctx.get('/api/track'));
      if(ctx.signal.aborted||!ctx.element.checkVisibility()||view3d.hidden)return;
      renderer=new ThreeView(view3d);renderer.setTrack(scene);ctx.element.dataset.viewReady='true';
      if(last)renderer.setSnapshot(last);
    }catch(error){
      if(error.name==='AbortError')return;
      disposeRenderer();status.textContent='三维视图不可用，使用轨迹视图：'+error.message;view3d.hidden=true;canvas.hidden=false;if(last)render2D(last);
    }finally{initializing=false;}
  }
  ctx.cleanup(disposeRenderer);
  ctx.interval(()=>{updateVisibility();if(renderer){const d=renderer.diagnostics();ctx.element.dataset.renderFrames=String(d.renderFrameCount);ctx.element.dataset.modelLoaded=String(d.modelLoaded);}},200);
  ctx.subscribe('workbench.visibility',()=>updateVisibility());
  ctx.subscribe('state', value => {lastLive=value;if(!replay) display(value);});
  ctx.subscribe('scene.changed', setScene);
  ctx.subscribe('time.scrub', packet => {if(packet?.frame){replay=true;display(packet.frame);}});
  display(await ctx.get('/api/state'));
  updateVisibility();
}
