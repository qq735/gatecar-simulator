const get = id => document.getElementById(id);
const labels = {simulation: '仿真', vehicle: '实车', demo: '示例'};
const reasons = {completed: '完成', collision: '碰撞', reset: '复位', shutdown: '服务退出',
  stopped: '已结束', manual_stop: '手动结束', stationary: '停车', disconnected: '串口断开',
  controller_error: '控制器错误', timeout: '超时', process_restart: '服务重启',
  duration_limit: '达到时长上限', storage_limit: '达到存储上限'};
const player = document.querySelector('.player');
const frameCache = new Map();
const shownFrames = new Map();
let run = null;
let selected = new URLSearchParams(location.search).get('run') || '';
let loadGeneration = 0;
let refreshGeneration = 0;
let playing = false;
let lastTick = 0;
let animation = 0;
let moment = 0;
let scenes = {raw: [], processed: []};
let times = [];
let plotBounds = null;

async function request(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error('读取回放失败（' + response.status + '）');
  return response;
}

function sourceLabel(item) {
  return item.metadata?.demo ? '示例' : labels[item.source] || item.source;
}

function dateLabel(value) {
  if (!value) return '';
  const date = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', {hour12: false});
}

async function refresh() {
  const generation = ++refreshGeneration;
  const list = await (await request('/api/replays')).json();
  if (generation !== refreshGeneration) return;
  const container = get('runs');
  container.replaceChildren();
  for (const item of list.runs) {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.id = item.id;
    button.setAttribute('aria-pressed', String(item.id === selected));
    button.textContent = item.title || sourceLabel(item);
    const detail = document.createElement('small');
    detail.textContent = [dateLabel(item.started_at), item.duration_s.toFixed(1) + ' s',
      item.active ? '录制中' : reasons[item.close_reason] || '已保存'].filter(Boolean).join(' · ');
    button.append(detail);
    button.addEventListener('click', () => load(item.id).catch(reportError));
    container.append(button);
  }
  get('message').textContent = list.runs.length ? '' : '暂无记录。启动一次仿真，或连接实车并发车后再回来。';
  if (!list.runs.length) {
    player.hidden = true;
    get('panels').hidden = true;
    return;
  }
  const preferred = list.runs.find(item => item.id === selected)?.id || list.runs[0].id;
  await load(preferred, preferred === run?.id);
}

async function load(id, keepTime = false) {
  const generation = ++loadGeneration;
  selected = id;
  setPlaying(false);
  document.querySelectorAll('#runs button').forEach(button =>
    button.setAttribute('aria-pressed', String(button.dataset.id === id)));
  const url = '/api/replays/' + encodeURIComponent(id);
  const next = await (await request(url)).json();
  if (selected !== id || generation !== loadGeneration) return;
  frameCache.clear();
  shownFrames.clear();
  for (const kind of ['raw', 'processed']) clearFrame(kind);
  run = next;
  for (const sample of run.samples) for (const key of ['pose','estimate']) {
    const point = sample[key];
    if (point && !Array.isArray(point)) sample[key] = [point.x_m,point.y_m,point.yaw_deg];
  }
  scenes = {raw: [], processed: []};
  for (const frame of run.frames) (scenes[frame.kind] || scenes.raw).push(frame);
  for (const frames of Object.values(scenes)) frames.sort((a,b) => a.time_s-b.time_s);
  times = [...new Set([...run.frames, ...run.samples].map(row => row.time_s))].sort((a,b) => a-b);
  plotBounds = measureBounds(run.samples);
  get('title').textContent = run.title || sourceLabel(run);
  get('summary').textContent = [sourceLabel(run), dateLabel(run.started_at), run.sample_count + ' 个轨迹采样',
    run.frame_count + ' 帧画面', run.active ? '录制中，刷新获取后续数据' : reasons[run.close_reason]]
    .filter(Boolean).join(' · ');
  get('timeline').max = run.duration_s;
  get('processedPanel').hidden = !scenes.processed.length;
  get('actualLegend').hidden = !run.samples.some(sample => sample.pose);
  get('pathNote').textContent = run.source === 'simulation'
    ? '估算轨迹与仿真起点和朝向对齐，坐标单位为米。'
    : '以本次发车为原点，X 为初始车头方向。打滑和陀螺仪零漂会随行程累积。';
  player.hidden = false;
  get('panels').hidden = false;
  get('message').textContent = '';
  setTime(keepTime ? moment : 0);
}

function earlier(list, time, getTime) {
  let lo = 0, hi = list.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (getTime(list[m]) <= time + .000001) lo = m + 1;
    else hi = m;
  }
  return lo - 1;
}

function setTime(time) {
  if (!run) return;
  moment = Math.max(0, Math.min(run.duration_s, time));
  get('timeline').value = moment;
  get('time').value = moment.toFixed(2) + ' / ' + run.duration_s.toFixed(2) + ' s';
  const index = earlier(run.samples, moment, sample => sample.time_s);
  const {left_m_s:left, right_m_s:right, yaw_deg_s:yaw} = run.samples[index]?.channels || {};
  get('measurements').textContent = Number.isFinite(left) && Number.isFinite(right)
    ? '左右轮速 ' + left.toFixed(2) + ' / ' + right.toFixed(2) + ' m/s'
      + (Number.isFinite(yaw) ? ' · 陀螺仪 ' + yaw.toFixed(1) + ' °/s' : '')
    : '当前时刻没有轮速数据。';
  drawPath(index);
  showFrame('raw');
  if (scenes.processed.length) showFrame('processed');
}

function clearFrame(kind, message = '') {
  const canvas = get(kind);
  canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);
  get(kind + 'Time').textContent = '';
  get(kind + 'Note').textContent = message;
}

async function showFrame(kind) {
  const frames = scenes[kind];
  const frame = frames[earlier(frames, moment, item => item.time_s)];
  const key = frame ? run.id + '/' + frame.index : '';
  if (shownFrames.get(kind) === key) return;
  shownFrames.set(kind, key);
  if (!frame) {
    clearFrame(kind, frames.length ? '此时尚未收到画面。'
      : '本次无相机画面。实车需要主控发送 GV1 图像帧。');
    return;
  }
  const promise = frameCache.get(key) || request('/api/replays/' + encodeURIComponent(run.id) + '/frames/' + frame.index)
    .then(response => frame.format === 'jpeg' ? response.blob() : response.arrayBuffer());
  frameCache.set(key, promise);
  if (frameCache.size > 12) frameCache.delete(frameCache.keys().next().value);
  try {
    const buffer = await promise;
    if (shownFrames.get(kind) !== key) return;
    const canvas = get(kind);
    canvas.style.aspectRatio = frame.width + '/' + frame.height;
    const ctx = canvas.getContext('2d');
    if (frame.format === 'jpeg') {
      const bitmap = await createImageBitmap(buffer);
      try {
        if (shownFrames.get(kind) !== key) return;
        canvas.width = bitmap.width;
        canvas.height = bitmap.height;
        ctx.drawImage(bitmap, 0, 0);
      } finally { bitmap.close(); }
    } else {
      const channels = frame.format === 'rgb24' ? 3 : 1;
      const bytes = new Uint8Array(buffer);
      if (bytes.length !== channels * frame.width * frame.height) throw new Error('帧长度错误');
      canvas.width = frame.width;
      canvas.height = frame.height;
      const image = ctx.createImageData(frame.width, frame.height);
      for (let from = 0, to = 0; from < bytes.length; from += channels, to += 4) {
        image.data[to] = bytes[from];
        image.data[to+1] = bytes[from+(channels === 3 ? 1 : 0)];
        image.data[to+2] = bytes[from+(channels === 3 ? 2 : 0)];
        image.data[to+3] = 255;
      }
      ctx.putImageData(image, 0, 0);
    }
    get(kind + 'Time').textContent = frame.time_s.toFixed(2) + ' s';
    get(kind + 'Note').textContent = '';
  } catch {
    frameCache.delete(key);
    if (shownFrames.get(kind) === key) clearFrame(kind, '这一帧无法读取。');
  }
}

function measureBounds(samples) {
  let bounds = null;
  for (const {pose, estimate} of samples) for (const point of [pose, estimate]) {
    if (!point) continue;
    const [x,y] = point;
    if (!bounds) bounds = [x,y,x,y];
    else bounds = [Math.min(bounds[0],x),Math.min(bounds[1],y),Math.max(bounds[2],x),Math.max(bounds[3],y)];
  }
  return bounds;
}

function drawPath(index = earlier(run?.samples || [], moment, item => item.time_s)) {
  const canvas = get('path');
  const {width, height} = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const ratio = Math.min(devicePixelRatio, 2);
  if (canvas.width !== Math.round(width*ratio)) canvas.width = Math.round(width*ratio);
  if (canvas.height !== Math.round(height*ratio)) canvas.height = Math.round(height*ratio);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio,0,0,ratio,0,0);
  ctx.clearRect(0,0,width,height);
  if (!plotBounds) {
    ctx.fillStyle = '#47616e';
    ctx.fillText('本次没有轨迹数据。',18,25);
    return;
  }
  const [x0,y0,x1,y1] = plotBounds;
  const scale = Math.min((width-44)/Math.max(.25,x1-x0),(height-44)/Math.max(.25,y1-y0));
  const px = x => width/2 + (x-(x0+x1)/2)*scale;
  const py = y => height/2 - (y-(y0+y1)/2)*scale;
  const spacing = 10 ** Math.ceil(Math.log10(26/scale));
  const step = scale*spacing;
  const firstX = (px(0)%step+step)%step, firstY = (py(0)%step+step)%step;
  ctx.beginPath();
  for (let x=firstX; x<width; x+=step) {ctx.moveTo(x,0);ctx.lineTo(x,height);}
  for (let y=firstY; y<height; y+=step) {ctx.moveTo(0,y);ctx.lineTo(width,y);}
  ctx.strokeStyle='#d8e5e9';
  ctx.stroke();
  ctx.fillStyle='#47616e';
  ctx.font='12px sans-serif';
  ctx.fillText('网格 ' + Number(spacing.toPrecision(2)) + ' m',8,17);
  for (const [key,color] of [['pose','#007e72'],['estimate','#ad521c']]) {
    ctx.beginPath();
    let started = false, last;
    const stride = Math.max(1, Math.ceil(index/3000));
    for (let i=0; i<=index; i+=stride) {
      const point = run.samples[i][key];
      if (!point) { started=false; continue; }
      if (started) ctx.lineTo(px(point[0]),py(point[1]));
      else {ctx.moveTo(px(point[0]),py(point[1]));started=true;}
      last = point;
    }
    const current = run.samples[index]?.[key];
    if (current && current !== last && started) ctx.lineTo(px(current[0]),py(current[1]));
    ctx.strokeStyle=color;ctx.lineWidth=2;ctx.setLineDash(key==='estimate'?[5,4]:[]);ctx.stroke();
    ctx.setLineDash([]);
    if (current) last = current;
    if (!last) continue;
    const x=px(last[0]),y=py(last[1]),angle=last[2]*Math.PI/180;
    ctx.beginPath();ctx.arc(x,y,4,0,Math.PI*2);ctx.fillStyle=color;ctx.fill();
    ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+12*Math.cos(angle),y-12*Math.sin(angle));ctx.stroke();
  }
}

function setPlaying(value) {
  cancelAnimationFrame(animation);
  playing = value;
  get('play').textContent = value ? '暂停' : '播放';
  if (value) {
    if (moment >= run.duration_s) setTime(0);
    lastTick = performance.now();
    animation = requestAnimationFrame(tick);
  }
}

function tick(now) {
  if (!playing) return;
  setTime(moment + (now-lastTick)*.001*Number(get('rate').value));
  lastTick = now;
  if (moment >= run.duration_s) setPlaying(false);
  else animation = requestAnimationFrame(tick);
}

function skip(direction) {
  if (!run) return;
  setPlaying(false);
  const prior = earlier(times, moment, value => value);
  const index = direction > 0 ? prior+1 : prior >= 0 && times[prior] < moment-.000001 ? prior : prior-1;
  setTime(times[Math.max(0,Math.min(times.length-1,index))] || 0);
}

function reportError(error) { get('message').textContent = error.message; }
get('refresh').onclick = () => refresh().catch(reportError);
get('play').onclick = () => { if (run?.duration_s > 0) setPlaying(!playing); };
get('previous').onclick = () => skip(-1);
get('next').onclick = () => skip(1);
get('timeline').oninput = () => { setPlaying(false);setTime(get('timeline').valueAsNumber); };
new ResizeObserver(() => drawPath()).observe(get('path'));
refresh().catch(reportError);
