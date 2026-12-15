import { createPluginUI } from '/plugins/app-plugins.js';
import { ThreeView } from './view3d.js';
import { showVision } from './vision.js';
const $=id=>document.getElementById(id),canvas=$('map'),ctx=canvas.getContext('2d');
let scene3d=null,viewMode='3d',simDebt=0,lastWall=performance.now(),networkRequests=0;
let track=null,snapshot=null,running=false,busy=false,scale=100,offset=[20,20],drag=null,fitPending=true;
const pluginHostOrigin=document.body.dataset.pluginHostOrigin||null;
let workbenchSection='run';
const stateLabels={ready:'就绪',running:'运行中',completed:'本轮完成',stopped:'已停止',collision:'碰撞停止',off_track:'偏离路线停止',timeout:'超时停止'};
async function api(path,data){
 const controller=new AbortController();
 // Compiling a controller may take 45 s, plus bounded worker startup/reset.
 const timeout=data===undefined?3000:['/api/reset','/api/import','/api/controller/workspace/run'].includes(path)?60000:10000;
 const timer=setTimeout(()=>controller.abort(),timeout);
 try{
  const options=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)};
  const response=await fetch(path,{...options,signal:controller.signal});
  const value=await response.json();
  if(!response.ok)throw new Error(value.error||response.statusText);
  return value;
 }catch(e){
  if(controller.signal.aborted)throw new Error('仿真请求超时（'+path+'）。操作已解锁，连接恢复后可重试。');
  throw e;
 }finally{clearTimeout(timer);}
}
function error(message){$('error').hidden=!message;$('error').textContent=message||'';}
let mutationPending=0,mutationQueue=Promise.resolve(),editorOpen;
const calibrationDefaults={camera_height_m:.20,camera_pitch_deg:30,camera_hfov_deg:70,motor_tau_s:.14,motor_deadzone:0,camera_delay_ms:0};
const calibrationKeys=Object.keys(calibrationDefaults);
let calibrationSignature;
const mutationControls=['driveModel','legacyCourse','gateMode','run','pause','reset','step20','mode','profile','speed','noise','left','right','controllerFile','collisionScenario','collisionSpeed','startCollisionTest','applyCalibration','restoreCalibration',...calibrationKeys];
function lockControls(locked){for(const id of mutationControls)$(id).disabled=locked;$('stopRecording').disabled=locked||!snapshot?.recording;}
function syncRunButton(){
 const terminal=snapshot?.terminal||['completed','collision','stopped','timeout','off_track'].includes(snapshot?.status);
 $('run').textContent=mutationPending?'请稍候…':terminal?'重置后开始':running?'运行中':snapshot?.status==='ready'?'开始':'继续';
}
function exclusive(action){
 mutationPending++;running=false;simDebt=0;lockControls(true);$('run').textContent='请稍候…';
 const task=mutationQueue.catch(()=>{}).then(async()=>{
  running=false;simDebt=0;
  while(busy)await new Promise(resolve=>setTimeout(resolve,10));
  busy=true;
  try{return await action();}finally{busy=false;}
 });
 mutationQueue=task.finally(()=>{
  mutationPending--;
  if(!mutationPending){
   lockControls(false);syncRunButton();
   // A run can start just after an idle poll. Do not wait for its 200 ms timer.
   if(pluginHostOrigin&&running&&hostedPollMs<200)scheduleHostedPoll(hostedPollMs);
  }
 });
 mutationQueue.catch(()=>{});
 return task;
}
async function openCode(){
 try{
  await bootReady;
  if(!editorOpen){
   const {createWorkspace}=await import('./workspace.js');
   editorOpen ||= createWorkspace(async()=>{const result=await api('/api/controller/workspace/template');return result.files;},runWorkspace);
  }
  await editorOpen();
 }catch(e){$('editorStatus').textContent='编辑器无法加载：'+e.message;}
}
const workspaceTabs=[$('simulationTab'),$('codeTab')];
function selectPanel(selected){
 const reopening=$('simulationPanel').hidden;
 for(const tab of workspaceTabs){const active=tab===selected;$(tab.getAttribute('aria-controls')).hidden=!active;tab.classList.toggle('is-active',active);tab.setAttribute('aria-selected',String(active));tab.tabIndex=active?0:-1;}
 if(selected===$('codeTab'))void openCode();
 else if(reopening)requestAnimationFrame(()=>{if(scene3d&&viewMode==='3d')scene3d.resize();fit();});
}
workspaceTabs.forEach((tab,index)=>{
 tab.onclick=()=>selectPanel(tab);
 tab.onkeydown=event=>{let next;if(event.key==='ArrowLeft')next=(index+workspaceTabs.length-1)%workspaceTabs.length;else if(event.key==='ArrowRight')next=(index+1)%workspaceTabs.length;else if(event.key==='Home')next=0;else if(event.key==='End')next=workspaceTabs.length-1;else return;event.preventDefault();workspaceTabs[next].focus();selectPanel(workspaceTabs[next]);};
});
async function runWorkspace(files){
 return exclusive(async()=>{
  const result=await api('/api/controller/workspace/run',{files,config:configuration()});
  snapshot=result.state;error('');update();draw();
  simDebt=0;lastWall=performance.now();running=true;
  if(pluginHostOrigin){snapshot=await api('/api/run',{});running=Boolean(snapshot.workbench_running);update();draw();}
  return result.diagnostics||'';
 });
}
function configuration(){
 const calibration={};
 for(const key of calibrationKeys){const input=$(key),value=input.valueAsNumber;if(!Number.isFinite(value)||value<Number(input.min)||value>Number(input.max)){input.reportValidity();throw Error('请检查标定参数：'+input.parentElement.textContent.trim());}calibration[key]=value;}
 return{drive_model:$('driveModel').value,legacy_course:$('legacyCourse').value,gate_mode:$('gateMode').value,mode:$('mode').value,profile:$('profile').value,speed_m_s:Number($('speed').value),manual_left_m_s:Number($('left').value),manual_right_m_s:Number($('right').value),camera_noise:Number($('noise').value),...calibration};
}
function syncCalibration(config){
 const values=calibrationKeys.map(key=>Number(config[key]??calibrationDefaults[key]));
 const signature=JSON.stringify(values);
 if(signature===calibrationSignature)return;
 calibrationKeys.forEach((key,index)=>{$(key).value=values[index];});
 calibrationSignature=signature;
 document.querySelector('.calibration').classList.remove('is-dirty');
 $('calibrationState').textContent='当前：'+(values[0]*100).toFixed(1)+' cm · 俯角 '+values[1]+'° · 视场 '+values[2]+'° · 电机 '+values[3].toFixed(2)+' s · 死区 '+(values[4]*100).toFixed(0)+'% · 延迟 '+values[5]+' ms';
}
function updateCollisionReport(){
 const collision=snapshot?.collision;
 $('collisionReport').classList.toggle('has-collision',Boolean(collision));
 $('showCollisionPoint').disabled=!Array.isArray(collision?.point_m);
 if(!collision){$('collisionSummary').textContent=snapshot?.status==='running'?'运行中，尚未接触':'尚未发生碰撞';$('collisionDetails').textContent='接触后显示碰撞对象、部位、位置、时间和碰前速度。';return;}
 const kind={brick:'砖障',obstacle:'砖障',wall:'墙面',boundary:'墙面'}[collision.kind]||collision.kind||'障碍';
 const part={body:'车体',chassis:'底板',left_wheel:'左后轮',right_wheel:'右后轮',rear_left:'左后轮',rear_right:'右后轮',caster:'前轮',front_wheel:'前轮'}[collision.part]||collision.part||'未知部位';
 $('collisionSummary').textContent='已碰撞并停止 · '+kind+(collision.id?' '+collision.id:'')+' · '+part;
 const point=collision.point_m,position=Array.isArray(point)&&point.every(Number.isFinite)?'X '+point[0].toFixed(3)+' / Y '+point[1].toFixed(3)+' m':'位置未提供';
 const time=Number.isFinite(collision.time_s)?collision.time_s.toFixed(3)+' s':'—';
 const speed=Number.isFinite(collision.speed_m_s)?Math.abs(collision.speed_m_s).toFixed(2)+' m/s':'—';
 $('collisionDetails').textContent=position+' · 时间 '+time+' · 碰前速度 '+speed;
 $('collisionTestState').textContent='已记录碰撞；可查看接触点或换一个场景重新测试。';
}
async function step20(){
 if(!snapshot||mutationPending)return;
 try{await exclusive(async()=>{snapshot=await api('/api/step',{ticks:4});update();draw();$('collisionTestState').textContent=snapshot.collision?'已记录碰撞。':'已暂停并推进 20 ms，可继续单步。';});}catch(e){error(e.message);}
}
async function collisionTest(){
 if(mutationPending)return;
 const input=$('collisionSpeed'),speed=input.valueAsNumber;
 if(!Number.isFinite(speed)||speed<.15||speed>4){input.reportValidity();return;}
 try{await exclusive(async()=>{
  snapshot=await api('/api/collision-test',{scenario:$('collisionScenario').value,speed_m_s:speed});
  if(Number.isFinite(snapshot.config?.speed_m_s)){$('speed').value=snapshot.config.speed_m_s;$('speedOut').textContent=snapshot.config.speed_m_s.toFixed(2)+' m/s';}
  error('');update();selectPanel($('simulationTab'));draw();
  simDebt=0;lastWall=performance.now();running=!['completed','collision','stopped','timeout'].includes(snapshot.status);
  if(pluginHostOrigin&&running){snapshot=await api('/api/run',{});running=Boolean(snapshot.workbench_running);update();draw();}
  $('collisionTestState').textContent=running?'测试已布置，正在接近障碍；可暂停或单步。':'测试已停止，请查看碰撞报告。';
 });}catch(e){error(e.message);$('collisionTestState').textContent='测试启动失败：'+e.message;}
}
$('step20').onclick=step20;
$('stopRecording').onclick=async()=>{
 try{await exclusive(async()=>{snapshot=await api('/api/stop',{});update();draw();});}
 catch(e){error(e.message);}
};
$('startCollisionTest').onclick=collisionTest;
$('showCollisionPoint').onclick=()=>{
 const point=snapshot?.collision?.point_m;if(!Array.isArray(point))return;
 selectPanel($('simulationTab'));$('follow').checked=false;selectView('2d');
 scale=Math.max(scale,Math.min(canvas.width,canvas.height)/1.2);
 offset=[canvas.width/2-point[0]*scale,canvas.height/2+point[1]*scale];draw();
};
for(const key of calibrationKeys)$(key).oninput=()=>{document.querySelector('.calibration').classList.add('is-dirty');$('calibrationState').textContent='参数有修改，点击“应用标定并复位”后生效。';};
$('applyCalibration').onclick=()=>{void reset();};
$('restoreCalibration').onclick=()=>{for(const key of calibrationKeys)$(key).value=calibrationDefaults[key];void reset();};
async function refreshTrack(){
 track=await api('/api/track');
 const open=track.environment==='open_field';
 $('mapTitle').textContent=track.title+' · '+track.length_m.toFixed(2)+' m';
 document.querySelector('.legend .white').nextSibling.textContent=open?'门框 / 圆柱 ':'白道 ';
 $('progress').previousElementSibling.textContent=open?'布局演示进度（观察值）':'路线进度（观察值）';
 $('showRoute').nextSibling.textContent=open?'显示布局演示线':'显示赛道中心线';
 $('camera').nextElementSibling.textContent=open?'针孔相机包含地面、立体门框与圆柱；未实车标定。':'平面针孔投影，白道几何与定制图共用；相机安装位置、曝光和噪声未实车标定。';
 scene3d?.setTrack(track);fit();
}
async function reset(){
 try{
  const settings=configuration();
  await exclusive(async()=>{
   $('recordingStatus').textContent=snapshot?.user_controller?'正在重新载入控制器并复位，可能需要数秒…':'正在复位…';
   snapshot=await api('/api/reset',settings);
   update();
   await refreshTrack();
   lastWall=performance.now();
   draw();
  });
 }catch(e){error(e.message);}
}
function update(){if(!snapshot)return;
 const task=snapshot.gate_task,taskStatus=$('taskStatus');
 taskStatus.hidden=!task;
 if(task)taskStatus.textContent=(task.blackout?'信标全部关闭':'当前激励：'+task.active_gate_id)+' · 已完成 '+task.visited_gate_ids.length+'/'+task.required_gates+' 扇门 · 罚时 '+task.penalty_s+' s';
 if(pluginHostOrigin){if(typeof snapshot.workbench_running==='boolean')running=snapshot.workbench_running;syncRunButton();}
 $('stopRecording').disabled=Boolean(mutationPending)||!snapshot.recording;
 $('recordingStatus').textContent=snapshot.recording_error||snapshot.stop_reason||(snapshot.recording?'正在录制相机画面和轨迹。':snapshot.status==='ready'?'开始运行后自动录制。':snapshot.status==='off_track'?'车辆偏离参考路线超过 1 m，本轮已停止。检查转向输出与相机输入后，可重置重跑。':'本次已结束，可在发车回放查看。');
const s=snapshot.state,c=snapshot.config;syncVehicle(c);syncCalibration(c);updateCollisionReport();if(pluginHostOrigin){applyWorkbenchSection();window.parent.postMessage({type:'gatecar:workbench-state',ready:true,state:snapshot,running:Boolean(snapshot.workbench_running??running),page:$('codePanel').hidden?'simulation':'code'},pluginHostOrigin);} $('mode').value=c.mode;$('profile').value=c.profile;$('status').textContent=stateLabels[snapshot.status]||snapshot.status;$('modeBadge').textContent=snapshot.mode_label||$('mode').selectedOptions[0]?.textContent;$('time').textContent=s.time_s.toFixed(2)+' s';$('wheels').textContent=s.left_m_s.toFixed(2)+' / '+s.right_m_s.toFixed(2)+' m/s';$('motion').textContent=s.speed_m_s.toFixed(2)+' m/s / '+s.yawrate_deg_s.toFixed(1)+'°/s';$('progress').textContent=snapshot.progress_m.toFixed(2)+' / '+snapshot.route_length_m.toFixed(2)+' m';$('manualBox').hidden=c.mode!=='manual';$('modeNote').textContent=c.mode==='demo'?'演示读取已知路线，便于观察地图，不代表用户算法过关。':c.mode==='manual'?'左右轮可独立正转、反转；轮差直接决定偏航。':'控制器接收传感器并输出左右轮速度，不接收真实路线。';if(snapshot.user_controller)$('controllerInfo').textContent=(snapshot.user_controller.filename||snapshot.user_controller.name||'工作区')+' · SHA256 '+(snapshot.user_controller.sha256||'').slice(0,16);error(snapshot.error);$('contactWarning').textContent=snapshot.demonstration_warning+(snapshot.obstacle_contacts?.length?' 已记录砖障包络重合'+snapshot.obstacle_contacts.length+'次。':'');const a=$('camera').getContext('2d'),im=a.createImageData(80,60);snapshot.camera_gray.forEach((v,i)=>{im.data[i*4]=v;im.data[i*4+1]=v;im.data[i*4+2]=v;im.data[i*4+3]=255});a.putImageData(im,0,0);showVision(snapshot.vision);window.__threewheelTest={ready:true,state:snapshot,track,get3d:()=>scene3d?.diagnostics?.()||({ready:!!scene3d,viewMode,modelLoaded:scene3d?.modelLoaded||false}),setView:mode=>selectView(mode),getTiming:()=>({running,simDebt,networkRequests}),reset:async v=>exclusive(async()=>{snapshot=await api('/api/reset',v);update();draw();return snapshot;}),step:async ticks=>exclusive(async()=>{snapshot=await api('/api/step',{ticks});update();draw();return snapshot;})};}
function toScreen(p){return[offset[0]+p[0]*scale,offset[1]-p[1]*scale]}
function path(points,close=true){if(!points.length)return;let q=toScreen(points[0]);ctx.moveTo(...q);for(const p of points.slice(1)){q=toScreen(p);ctx.lineTo(...q)}if(close)ctx.closePath()}
function fit(){if(!track)return;if(scene3d&&viewMode==='3d')scene3d.fit();if(canvas.width<=90||canvas.height<=90)return;const ps=track.room.vertices,xs=ps.map(p=>p[0]),ys=ps.map(p=>p[1]);const lo=[Math.min(...xs),Math.min(...ys)],hi=[Math.max(...xs),Math.max(...ys)];scale=Math.min((canvas.width-90)/(hi[0]-lo[0]),(canvas.height-90)/(hi[1]-lo[1]));offset=[(canvas.width-(hi[0]-lo[0])*scale)/2-lo[0]*scale,(canvas.height+(hi[1]-lo[1])*scale)/2+lo[1]*scale];draw();}
function bodyPolygon(cx,cy,heading,local){const cs=Math.cos(heading),sn=Math.sin(heading);return local.map(([x,y])=>[cx+x*cs-y*sn,cy+x*sn+y*cs])}
function vehicle(){if(!snapshot)return;const s=snapshot.state,c=snapshot.config;const heading=s.yaw_deg*Math.PI/180,x=s.x_m,y=s.y_m,L=c.wheelbase_m,T=c.track_width_m;ctx.beginPath();path(bodyPolygon(x,y,heading,[[-.018,-.059],[L-.007,-.059],[L+.025,0],[L-.007,.059],[-.018,.059]]));ctx.fillStyle='#ff8c42';ctx.fill();ctx.lineWidth=1.5;ctx.strokeStyle='#533617';ctx.stroke();for(const ly of[-T/2,T/2]){ctx.beginPath();path(bodyPolygon(x,y,heading,[[-.032,ly-.0135],[.032,ly-.0135],[.032,ly+.0135],[-.032,ly+.0135]]));ctx.fillStyle='#112534';ctx.fill();}ctx.beginPath();path(bodyPolygon(x,y,heading,[[L-.029,-.014],[L+.029,-.014],[L+.029,.014],[L-.029,.014]]));ctx.fillStyle='#b93129';ctx.fill();ctx.strokeStyle='#f6e0c6';ctx.lineWidth=1;ctx.stroke();for(const ly of[-.032,.032]){const p=toScreen(bodyPolygon(x,y,heading,[[.073,ly]])[0]);ctx.beginPath();ctx.arc(p[0],p[1],.025*scale,0,Math.PI*2);ctx.fillStyle='#cf6434';ctx.fill();ctx.strokeStyle='#5f3c20';ctx.stroke();}const tip=toScreen(bodyPolygon(x,y,heading,[[L+.042,0]])[0]),base=toScreen([x,y]);ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(...base);ctx.lineTo(...tip);ctx.stroke();}
function drawCollisionMarker(){
 const point=snapshot?.collision?.point_m;
 if(!Array.isArray(point)||point.length<2||!point.every(Number.isFinite))return;
 const p=toScreen(point),d=Math.min(devicePixelRatio,2),radius=9*d;
 ctx.save();ctx.strokeStyle='#ffffff';ctx.fillStyle='#e34e43';ctx.lineWidth=2*d;ctx.beginPath();ctx.arc(p[0],p[1],radius,0,Math.PI*2);ctx.fill();ctx.stroke();
 ctx.strokeStyle='#fff';ctx.lineWidth=2*d;ctx.beginPath();ctx.moveTo(p[0]-5*d,p[1]);ctx.lineTo(p[0]+5*d,p[1]);ctx.moveTo(p[0],p[1]-5*d);ctx.lineTo(p[0],p[1]+5*d);ctx.stroke();
 ctx.font='bold '+12*d+'px Microsoft YaHei';ctx.textAlign='left';ctx.lineWidth=4*d;ctx.strokeStyle='#fff';ctx.strokeText('碰撞点',p[0]+13*d,p[1]-12*d);ctx.fillStyle='#b82f25';ctx.fillText('碰撞点',p[0]+13*d,p[1]-12*d);ctx.restore();
}
function draw(){if(scene3d){scene3d.setSnapshot(snapshot);scene3d.setRouteVisible($('showRoute').checked);}if(viewMode==='3d')return;ctx.clearRect(0,0,canvas.width,canvas.height);if(!track)return;if($('follow').checked&&snapshot){offset=[canvas.width/2-snapshot.state.x_m*scale,canvas.height/2+snapshot.state.y_m*scale];}ctx.beginPath();path(track.room.vertices);ctx.fillStyle=track.background_color||'#374373';ctx.fill();ctx.lineWidth=2;ctx.strokeStyle='#293846';ctx.stroke();for(const poly of track.road.polygons){ctx.beginPath();path(poly.exterior);for(const h of poly.holes)path(h);ctx.fillStyle=track.road_color||'#ffffff';ctx.fill('evenodd');}if($('showRoute').checked){ctx.save();ctx.setLineDash([6,5]);ctx.beginPath();path(track.route.points,false);ctx.lineWidth=1.5;ctx.strokeStyle='#ee7b62';ctx.stroke();ctx.restore();}for(const f of track.features||[]){const p=toScreen(f.centre||[0,0]);if(f.collision_only)continue;if(['obstacle','brick'].includes(f.kind)){ctx.save();ctx.translate(...p);ctx.rotate(-(f.heading_rad||0));ctx.fillStyle=f.color||'#b97849';if(f.radius_m){ctx.beginPath();ctx.arc(0,0,Number(f.radius_m)*scale,0,Math.PI*2);ctx.fill();}else ctx.fillRect(-Number(f.length_m||.24)*scale/2,-Number(f.width_m||.115)*scale/2,Number(f.length_m||.24)*scale,Number(f.width_m||.115)*scale);ctx.restore();}else if(['gate','gap','break','interruption','ramp'].includes(f.kind)){ctx.save();ctx.translate(...p);ctx.rotate(-(f.heading_rad||0));ctx.strokeStyle=f.color||(f.kind==='ramp'?'#63bec7':'#ffbd6a');ctx.lineWidth=2;ctx.strokeRect(-Number(f.length_m||.1)*scale/2,-Number(f.width_m||.45)*scale/2,Number(f.length_m||.1)*scale,Number(f.width_m||.45)*scale);ctx.restore();}else if(f.kind==='grid'||f.kind==='bump'){ctx.save();ctx.translate(...p);ctx.rotate(-(f.heading_rad||0));ctx.strokeStyle=f.color||'#9eb0b6';ctx.lineWidth=1;if(f.kind==='bump'){ctx.fillStyle=f.color||'#132b4a';ctx.beginPath();ctx.arc(0,0,f.radius_m*scale,0,Math.PI*2);ctx.fill();ctx.stroke();}else{const l=f.length_m*scale,w=f.width_m*scale,pitch=Math.max(3,(f.pitch_m||.008)*scale);ctx.beginPath();for(let x=-l/2;x<=l/2;x+=pitch){ctx.moveTo(x,-w/2);ctx.lineTo(x,w/2);}for(let y=-w/2;y<=w/2;y+=pitch){ctx.moveTo(-l/2,y);ctx.lineTo(l/2,y);}ctx.stroke();}ctx.restore();}else if(f.kind==='zebra'){const h=f.heading_rad||0,count=f.count||5,bar=f.strip_width_m||.025,gap=f.gap_m||.025,lateral=f.strip_length_m||.1;for(let i=0;i<count;i++){const u=(i-(count-1)/2)*(bar+gap);ctx.beginPath();path(bodyPolygon(f.centre[0],f.centre[1],h,[[u-bar/2,-lateral/2],[u+bar/2,-lateral/2],[u+bar/2,lateral/2],[u-bar/2,lateral/2]]));ctx.fillStyle='#111111';ctx.fill();}}else if(f.kind==='cone'){ctx.beginPath();ctx.moveTo(p[0],p[1]-7);ctx.lineTo(p[0]+6,p[1]+5);ctx.lineTo(p[0]-6,p[1]+5);ctx.closePath();ctx.fillStyle='#2e6caa';ctx.fill();ctx.strokeStyle='#d1e2fa';ctx.lineWidth=1;ctx.stroke();}else if(f.kind==='portal'){ctx.save();ctx.translate(...p);ctx.rotate(-(f.heading_rad||0));ctx.setLineDash([3,3]);ctx.strokeStyle='#ffc978';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(0,-.225*scale);ctx.lineTo(0,.225*scale);ctx.stroke();ctx.restore();}if(f.label||f.id){ctx.font='11px Microsoft YaHei';ctx.textAlign='center';ctx.fillStyle='#203344';ctx.strokeStyle='#ffffff';ctx.lineWidth=3;const label=f.label||f.id;ctx.strokeText(label,p[0],p[1]-12);ctx.fillText(label,p[0],p[1]-12);}}if(snapshot?.trace?.length){ctx.beginPath();path(snapshot.trace,false);ctx.strokeStyle='#f4d450';ctx.lineWidth=2;ctx.stroke();}vehicle();const p=toScreen(track.start?[track.start.x_m,track.start.y_m]:track.route.points[0]);ctx.fillStyle='#1dcaa5';ctx.beginPath();ctx.arc(p[0],p[1],4,0,Math.PI*2);ctx.fill();drawCollisionMarker();}
async function hostedRun(start){
 try{await exclusive(async()=>{snapshot=await api(start?'/api/run':'/api/pause',{});running=Boolean(snapshot.workbench_running);update();draw();});}catch(e){error(e.message);}
}
$('run').onclick=()=>{if(!snapshot||mutationPending)return;if(pluginHostOrigin){void hostedRun(!running);return;}running=!running;simDebt=0;lastWall=performance.now();$('run').textContent=running?'运行中':'继续';};$('pause').onclick=()=>{if(pluginHostOrigin){void hostedRun(false);return;}running=false;simDebt=0;$('run').textContent='继续';};$('reset').onclick=reset;$('fit').onclick=fit;$('showRoute').onchange=draw;$('follow').onchange=()=>{if(scene3d){const mode=$('follow').checked?'follow':'orbit';$('cameraView').value=mode;scene3d.setCameraMode(mode);} $('follow').checked?draw():fit()};$('showCamera').onchange=()=>{$('camera').hidden=!$('showCamera').checked};$('speed').oninput=()=>{$('speedOut').textContent=Number($('speed').value).toFixed(2)+' m/s'};$('noise').oninput=()=>{$('noiseOut').textContent=$('noise').value};for(const id of['legacyCourse','gateMode','mode','profile','speed','noise','left','right'])$(id).onchange=reset;$('csv').onclick=()=>window.location='/api/log.csv';
$('controllerFile').onchange=async()=>{const input=$('controllerFile'),f=input.files[0];if(!f)return;try{await exclusive(async()=>{const bytes=new Uint8Array(await f.arrayBuffer());let binary='';for(const b of bytes)binary+=String.fromCharCode(b);snapshot=await api('/api/import',{filename:f.name,base64:btoa(binary)});$('mode').value='user_code';update();draw();});}catch(e){error(e.message);}finally{input.value='';}};
canvas.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,offset:[...offset]};canvas.setPointerCapture(e.pointerId);$('follow').checked=false};canvas.onpointermove=e=>{if(drag){const r=canvas.getBoundingClientRect(),sx=canvas.width/r.width,sy=canvas.height/r.height;offset=[drag.offset[0]+(e.clientX-drag.x)*sx,drag.offset[1]+(e.clientY-drag.y)*sy];draw()}};canvas.onpointerup=()=>drag=null;canvas.onwheel=e=>{e.preventDefault();const r=canvas.getBoundingClientRect(),px=(e.clientX-r.left)*canvas.width/r.width,py=(e.clientY-r.top)*canvas.height/r.height;const factor=Math.exp(-e.deltaY*.001);offset=[px+(offset[0]-px)*factor,py+(offset[1]-py)*factor];scale*=factor;draw()};
new ResizeObserver(()=>{const r=canvas.parentElement.getBoundingClientRect();if(!r.width||!r.height)return;const d=Math.min(devicePixelRatio,2);canvas.width=Math.round(r.width*d);canvas.height=Math.round(r.height*d);fit()}).observe(canvas.parentElement);
const hostedPollMs=Number(document.body.dataset.runningPollMs)||200;
let hostedPollTimer,hostedClosed=false;
function scheduleHostedPoll(delay){
 clearTimeout(hostedPollTimer);
 if(!hostedClosed)hostedPollTimer=setTimeout(pollHostedState,delay);
}
async function pollHostedState(){
 if(hostedClosed)return;
 const started=performance.now();
 let nextDelay=200;
 try{
  if(!busy&&!mutationPending){busy=true;networkRequests++;
   try{
    const value=await api('/api/state');
    if(!hostedClosed&&!mutationPending){
     snapshot=value;running=Boolean(value.workbench_running);update();draw();
     if(value.workbench_error)error(value.workbench_error);
     // Keep one request in flight. Include transport and draw time in the
     // active interval, without queuing catch-up polls on a slow machine.
     if(running&&hostedPollMs<200&&!document.hidden&&!$('simulationPanel').hidden)
      nextDelay=Math.max(4,hostedPollMs-(performance.now()-started));
    }
   }
   finally{busy=false;}
  }
 }catch(e){error(e.message);}
 finally{scheduleHostedPoll(nextDelay);}
}
function loop(now){
 const wallDt=Math.min(.15,Math.max(0,(now-lastWall)/1000));lastWall=now;
 if(running)simDebt=Math.min(.6,simDebt+wallDt);
 if(running&&!busy&&!mutationPending&&simDebt>=.035){
   const ticks=Math.min(40,Math.floor(simDebt/.005));simDebt-=ticks*.005;busy=true;networkRequests++;
   api('/api/step',{ticks}).then(s=>{snapshot=s;update();draw();if(['completed','collision','stopped','timeout'].includes(snapshot.status)){running=false;simDebt=0;$('run').textContent='重置后开始';}}).catch(e=>{error(e.message);running=false;simDebt=0;}).finally(()=>busy=false);
 }
 requestAnimationFrame(loop);
}
function syncVehicle(c){const legacy=c.drive_model==='front_steer';$('driveModel').value=c.drive_model||'differential';$('legacyOptions').hidden=!legacy;$('legacyCourse').value=c.legacy_course||'room';$('gateMode').value=c.gate_mode||'all';$('vehicleBadge').textContent=legacy?'四轮舵机 / 电磁门':'三轮差速';$('vehicleLegend').textContent=legacy?'原版舵机车':'三轮车';$('profileSettings').hidden=legacy;$('controllerFile').accept=legacy?'.py,.c,.cpp,.zip':'.py';$('geometryNote').textContent=legacy?'原版轴距 200 mm，轮距 145 mm；保留舵机、电磁接收和门框判定。':'CAD137 轴距 137 mm；规则配置 150 mm，轮距 155 mm。仅改变仿真配置。';$('modelScope').textContent=legacy?'固定步长 5 ms，原版舵机转向、电机延迟、矩形线圈电磁接收与多门判定。尚未实车标定。':'固定步长 5 ms，差速运动学与轮速延迟、连续碰撞几何。坡道、轮胎侧滑和冲击未作完整动力学。';$('legacyMetrics').hidden=!legacy;if(legacy)$('legacyMetrics').textContent='电磁 ADC：'+snapshot.state.adc_l+' / '+snapshot.state.adc_r+' · 舵角 '+snapshot.state.steer_deg+'° · 已过门 '+snapshot.state.passed_gates;for(const o of $('mode').querySelectorAll('[data-legacy]'))o.hidden=!legacy;document.querySelector('.collision-test').hidden=legacy;$('profile').disabled=legacy||Boolean(mutationPending);}
$('driveModel').onchange=()=>{$('mode').value='demo';void reset();};
const pluginUI=createPluginUI({api,mutate:exclusive,getState:()=>snapshot,loadVehicle:url=>scene3d?.loadVehicle(url),refresh:async()=>{snapshot=await api('/api/state');await refreshTrack();update();draw();}});
const pluginChanges=new BroadcastChannel('gatecar-plugins');
pluginChanges.onmessage=()=>{void exclusive(async()=>{snapshot=await api('/api/state');await refreshTrack();await pluginUI.refresh();update();draw();}).catch(e=>error(e.message));};
$('refreshPlugins').onclick=()=>pluginUI.refresh().catch(e=>error(e.message));
const bootReady=Promise.all([api('/api/track'),api('/api/state')]).then(([t,s])=>{
 track=t;snapshot=s;
 $('mapTitle').textContent=t.title+' · '+t.length_m.toFixed(2)+' m';
 update();
 try{
  scene3d=new ThreeView($('scene3d'),{bufferByArrival:hostedPollMs<200});scene3d.setTrack(t);scene3d.setSnapshot(s);
  scene3d.setCameraMode('orbit');selectView('3d');
 }catch(e){
  $('renderNotice').hidden=false;$('renderNotice').textContent='3D未能启动，已切换2D：'+e.message;selectView('2d');
 }
 fit();
 void pluginUI.refresh().catch(e=>error(e.message));
 lastWall=performance.now();
 if(pluginHostOrigin)void pollHostedState();else requestAnimationFrame(loop);
}).catch(e=>error(e.message));

function selectView(mode){viewMode=mode;$('map').hidden=mode!=='2d';$('scene3d').hidden=mode!=='3d';$('cameraView').disabled=mode!=='3d';$('view3dButton').classList.toggle('is-active',mode==='3d');$('view2dButton').classList.toggle('is-active',mode==='2d');if(scene3d&&mode==='3d'){scene3d.resize();scene3d.setCameraMode($('cameraView').value);}fit();}
$('view3dButton').onclick=()=>selectView('3d');$('view2dButton').onclick=()=>selectView('2d');$('cameraView').onchange=()=>{if(scene3d){scene3d.setCameraMode($('cameraView').value);$('follow').checked=$('cameraView').value==='follow';}};

function applyWorkbenchSection(){
 if(!pluginHostOrigin)return;
 const section=$('codePanel').hidden?workbenchSection:'code';
 const groups={run:['运行方式','车辆和速度','传感器','适用范围'],vehicle:['运行方式','车辆和速度','适用范围'],
  calibration:['传感器','相机与电机标定'],sensors:['传感器'],modules:['插件模块'],collision:['运行方式','碰撞验证','适用范围'],
  code:['运行方式','自己的控制代码']};
 for(const node of document.querySelectorAll('main>aside>section')){
  const title=node.querySelector('h2')?.textContent||'';
  let visible=node.dataset.workbenchSections
   ?node.dataset.workbenchSections.split(' ').includes(section)
   :(groups[section]||groups.run).includes(title);
  if(title==='碰撞验证'&&snapshot?.config?.drive_model==='front_steer')visible=false;
  node.hidden=!visible;
 }
}
if(pluginHostOrigin){
 let heartbeat;
 try{heartbeat=new Worker('/plugins/workbench-heartbeat.js');}catch(e){console.warn('Independent workbench heartbeat unavailable:',e.message);}
 window.addEventListener('pagehide',()=>{hostedClosed=true;clearTimeout(hostedPollTimer);heartbeat?.postMessage('stop');heartbeat?.terminate();navigator.sendBeacon('/api/pause',new Blob(['{}'],{type:'application/json'}));});
 document.querySelector('.workspace-tabs').hidden=true;
 window.__gatecarHosted={
  async navigate(page,section){await bootReady;workbenchSection=section||'run';selectPanel(page==='code'?$('codeTab'):$('simulationTab'));applyWorkbenchSection();},
  async vehicle(model){
   await bootReady;
   if(!['differential','front_steer'].includes(model)){error('此车型请通过服务面板选择引擎插件');return;}
   $('driveModel').value=model;$('mode').value='demo';
   await reset();
  },
  async scene(){
   await bootReady;
   try{await exclusive(async()=>{snapshot=await api('/api/state');await refreshTrack();update();draw();});}
   catch(e){error(e.message);}
  },
  async pause(){await bootReady;await hostedRun(false);}
 };
}
