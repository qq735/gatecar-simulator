const get = id => document.getElementById(id);
let state = null;
let simulation = [];
let pending = false;
let actionError = '';
let requestGeneration = 0;

async function api(path, body) {
  const options = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || response.statusText);
  return result;
}

async function scan() {
  const selected = get('port').value;
  const result = await api('/api/hardware/ports');
  get('port').replaceChildren(...result.ports.map(item => new Option(`${item.port} · ${item.name}`, item.port)));
  if (!result.ports.length) get('port').add(new Option('未找到串口', ''));
  if (result.ports.some(item => item.port === selected)) get('port').value = selected;
  render();
  if (!result.available) get('linkState').textContent = result.error;
}

async function signal(path, args) {
  if (pending) return;
  pending = true;
  actionError = '';
  requestGeneration++;
  render();
  try {
    state = await api(path, args);
  } catch (error) {
    pending = false;
    actionError = error.message;
    render();
    return;
  }
  pending = false;
  render();
}

function render() {
  const {status,source,port,error,received,lost,bad,latest} = state || {};
  const labels = {live: '正在接收', waiting: '等待 GC1 遥测帧', error: '连接中断', disconnected: '未连接'};
  const prefix = source === 'demo' ? '示例数据 · ' : port ? `${port} · ` : '';
  get('linkState').textContent = pending ? '正在切换数据源…' : actionError || prefix + (labels[status] || '未连接') + (error ? ` · ${error}` : received ? ` · ${received} 帧 · 丢帧 ${lost} · 无效 ${bad}` : '');
  get('connect').disabled = pending || !get('port').value;
  get('disconnect').disabled = pending || !source;
  get('demo').disabled = pending;
  get('recordStart').disabled = pending || !source || status === 'error' || !!state?.recording;
  get('recordStop').disabled = pending || !state?.recording;
  const frames = state?.frames_received || 0;
  get('recordingState').textContent = (state?.recording ? '正在录制' : '自动识别发车') + ' · 本次连接已收到 ' + frames + ' 帧画面';
  get('speed').textContent = latest ? `${latest.left_m_s.toFixed(2)} / ${latest.right_m_s.toFixed(2)} m/s` : '—';
  get('yaw').textContent = latest ? `${latest.yaw_deg_s.toFixed(1)} °/s` : '—';
  get('battery').textContent = latest ? `${latest.battery_v.toFixed(2)} V` : '—';
  get('pwm').textContent = latest ? `${(latest.left_pwm/100).toFixed(1)}% / ${(latest.right_pwm/100).toFixed(1)}%` : '—';
  draw();
}

function draw() {
  const chart = get('chart');
  const w = chart.clientWidth, h = chart.clientHeight;
  if (!w || !h) return;
  const ratio = Math.min(window.devicePixelRatio, 2);
  chart.width = Math.round(w * ratio);
  chart.height = Math.round(h * ratio);
  const ctx = chart.getContext('2d');
  ctx.scale(ratio,ratio);
  const actual = state?.samples || [];
  const series = get('compare').checked ? simulation : [];
  const maxTime = Math.max(10000, actual.at(-1)?.elapsed_ms || 0, series.at(-1)?.elapsed_ms || 0);
  const start = maxTime - 10000;
  const visible = [actual, series].map(data => data.filter(row => row.elapsed_ms >= start));
  const maxSpeed = Math.max(1, Math.ceil(Math.max(0,...visible.flatMap(data => data.map(row => Math.max(Math.abs(row.left_m_s), Math.abs(row.right_m_s))))) * 2) / 2);
  const x = ms => 44 + (ms - start) * (w - 57) / 10000;
  const y = speed => h/2 - speed * (h - 45) / (2*maxSpeed);
  ctx.font = '11px sans-serif';
  ctx.fillStyle = '#4d6976';
  for (const speed of [-maxSpeed, -maxSpeed/2, 0, maxSpeed/2, maxSpeed]) {
    ctx.beginPath();ctx.moveTo(44,y(speed));ctx.lineTo(w - 13,y(speed));
    ctx.strokeStyle = speed ? '#d7e3e8' : '#a9bdc6';ctx.stroke();
    ctx.fillText(`${speed.toFixed(1)}`, 5, y(speed) + 4);
  }
  for (let index = 0; index <= 5; index++) {
    const ms = start + index*2000;
    ctx.fillText(`${(ms/1000).toFixed(0)}s`, Math.min(x(ms), w - 25), h - 6);
  }
  visible.forEach((rows, index) => {
    ctx.setLineDash(index ? [5,4] : []);
    for (const [key, color] of [['left_m_s','#156abc'],['right_m_s','#b75116']]) {
      ctx.beginPath();ctx.strokeStyle = color;ctx.lineWidth = 1.6;
      rows.forEach((row, i) => i ? ctx.lineTo(x(row.elapsed_ms),y(row[key])) : ctx.moveTo(x(row.elapsed_ms),y(row[key])));
      ctx.stroke();
    }
  });
}

get('scan').onclick = () => scan().catch(error => get('linkState').textContent = error.message);
get('port').onchange = render;
get('connect').onclick = () => signal('/api/hardware/connect',{source:'serial',port:get('port').value,baud:Number(get('baud').value)});
get('demo').onclick = () => signal('/api/hardware/connect',{source:'demo'});
get('disconnect').onclick = () => signal('/api/hardware/disconnect',{});
get('recordStart').onclick = () => signal('/api/hardware/record/start',{});
get('recordStop').onclick = () => signal('/api/hardware/record/stop',{});
get('compare').onchange = async () => {
  get('compareInfo').hidden = !get('compare').checked;
  if (get('compare').checked) {
    try { simulation = (await api('/api/sim/telemetry')).samples; }
    catch { simulation = []; }
    get('compareInfo').textContent = simulation.length ? '虚线为仿真，以各自记录起点对齐' : '暂无仿真记录，请先在仿真页运行一段';
  }
  draw();
};
new ResizeObserver(draw).observe(get('chart'));
get('scan').onclick();
async function refresh() {
  try {
    if (!pending) {
      const generation = requestGeneration;
      const next = await api('/api/hardware/state');
      if (!pending && generation === requestGeneration) { state = next; render(); }
    }
  } catch { get('linkState').textContent = '本地服务连接中断。'; }
  setTimeout(refresh,350);
}
refresh();
