const $ = id => document.getElementById(id);
const market = '/api/plugin-market/v1';
const assistant = '/api/plugin-assistant/v1';
const changes=new BroadcastChannel('gatecar-plugins');
const hostOrigin = window.parent !== window && document.body.dataset.pluginHostOrigin;
document.documentElement.classList.toggle('market-embedded', Boolean(hostOrigin));
let activeCatalog=null;
let activeSource='';
let favorites=[];
let installedPlugins=new Map();
let installing=false;
const categories=['场地与比赛','车辆与控制','传感器','编辑与分析','界面与外观','外部工具'];
const types = {map: '地图插件', track: '白道插件', code: '代码插件'};

const stages = {
  deltaIndex: '正在核对更新文件清单', delta: '正在复用本机文件并组装更新包',
  index: '正在检查插件索引', connect: '正在连接 GitHub', download: '正在下载插件包',
  upload: '正在上传本地 ZIP', local: '正在读取本机插件', extract: '正在解压并检查文件',
  verify: '正在验证插件清单', install: '正在安装插件', commit: '正在保存安装记录'
};
const tracked = new Map([
  [market+'/updates','index'], [market+'/inspect','index'], [market+'/reinstall','connect'],
  [assistant+'/inspect','connect'], [assistant+'/local','local'], [assistant+'/confirm','install']
]);
const transferHeader = 'X-GateCar-Transfer';
let activeTransfer = false;

function sizeLabel(bytes) {
  if (bytes < 1024) return bytes+' B';
  if (bytes < 1048576) return (bytes/1024).toFixed(1)+' KiB';
  return (bytes/1048576).toFixed(1)+' MiB';
}

async function withProgress(initial, task) {
  if (activeTransfer) throw Error('上一个插件包仍在处理，请稍后重试。');
  const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), n=>n.toString(16).padStart(2,'0')).join('');
  const panel = $('packageProgress'), bar = $('packageBar');
  const started = performance.now();
  const controller = new AbortController();
  let timer, current = initial, loaded = 0, total = null;
  function paint(stage, done = 0, expected = null) {
    if (controller.signal.aborted) return;
    // XHR and the server may report different portions of the same upload.
    if (stage === 'upload' && (current !== 'upload' || done < loaded)) return;
    current = stage;
    loaded = done;
    total = expected;
    $('packageStage').textContent = stages[stage];
    let count = loaded ? sizeLabel(loaded) : '';
    if (total > 0) {
      const percent = Math.min(100, Math.floor(loaded / total * 100));
      bar.value = percent;
      count = sizeLabel(loaded)+' / '+sizeLabel(total)+' · '+percent+'%';
    } else {
      bar.removeAttribute('value');
    }
    $('packageCount').textContent = count;
  }
  function clock() {
    $('packageTime').textContent = '已用 '+Math.floor((performance.now()-started)/1000)+' 秒';
  }
  async function poll() {
    try {
      const response = await fetch(assistant+'/progress', {
        headers:{[transferHeader]:key}, cache:'no-store', signal:controller.signal
      });
      if (response.ok) {
        const data = await response.json();
        if (data.stage) paint(data.stage, data.loaded, data.total);
      }
    } catch { /* The POST remains authoritative even if telemetry is interrupted. */ }
    if (!controller.signal.aborted) timer=setTimeout(poll, current==='download'?400:130);
  }
  activeTransfer = true;
  paint(initial);
  clock();
  panel.hidden = false;
  const interval = setInterval(clock, 500);
  timer=setTimeout(poll, 70);
  try {
    return await task(key, paint);
  } finally {
    controller.abort();
    clearTimeout(timer);
    clearInterval(interval);
    panel.hidden = true;
    activeTransfer = false;
  }
}

async function request(path, body) {
  const send = async key => {
    const options = body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type':'application/json'}, body:JSON.stringify(body)
    };
    if (key) options.headers[transferHeader] = key;
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) throw Error(result.error || response.statusText);
    return result;
  };
  return tracked.has(path) ? withProgress(tracked.get(path), send) : send();
}

async function run(task) {
  $('marketStatus').textContent = '';
  try { await task(); }
  catch (error) { $('marketStatus').textContent = error.message; }
}

function node(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function button(label, task) {
  const element = node('button', label);
  element.type = 'button';
  element.onclick = async () => {
    element.disabled = true;
    try { await run(task); }
    finally { element.disabled = false; }
  };
  return element;
}

function showSection(section) {
  const panels = [...document.querySelectorAll('[data-market-section]')];
  if (!panels.some(panel => panel.dataset.marketSection === section)) return;
  for (const panel of panels) panel.hidden = panel.dataset.marketSection !== section;
  for (const tab of document.querySelectorAll('[data-market-target]')) {
    tab.setAttribute('aria-pressed', String(tab.dataset.marketTarget === section));
  }
  window.scrollTo(0, 0);
  if (section === 'installed') refresh().catch(error => { $('marketStatus').textContent = error.message; });
}

function navigateTo(section) {
  if (hostOrigin) {
    window.parent.postMessage({type:'gatecar:navigate', route:section === 'installed' ? 'plugins' : 'market', section}, hostOrigin);
  } else {
    showSection(section);
  }
}

async function confirmInstall(result) {
  const dialog = $('installDialog');
  const transfer = result.transfer;
  const summary = transfer?.mode === 'incremental'
    ? '增量更新 · 下载 '+sizeLabel(transfer.downloaded)+' · 复用 '+sizeLabel(transfer.reused)+'（'+transfer.files+' 个完整文件'+(transfer.partial?'，'+transfer.partial+' 个分段文件':'')+'）'
    : transfer?.mode === 'full' ? '已使用固定版本的完整包。' : '';
  $('installDetails').textContent = [
    result.name, types[result.kind], result.version, result.github_url, result.source_path, result.commit,
    summary,
    installedPlugins.has(result.id) ? '将替换已安装版本。更新代码插件后需要重新启用。' : '',
    result.kind === 'code' ? '安装后默认停用。启用时会在本机运行插件代码。' : ''
  ].filter(Boolean).join('\n');
  if (dialog.open) throw Error('请先处理当前安装确认');
  dialog.returnValue = '';
  const decision = new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue), {once: true}));
  dialog.showModal();
  if (await decision !== 'install') {
    await request(assistant + '/discard', {confirmation: result.confirmation});
    $('marketStatus').textContent='已取消安装。';
    return false;
  }
  await request(assistant + '/confirm', {confirmation: result.confirmation});
  changes.postMessage('changed');
  navigateTo('installed');
  $('marketStatus').textContent = '插件安装完成。';
  return true;
}

async function inspectAndInstall(task) {
  if(installing)return;
  installing=true;
  const buttons=[...document.querySelectorAll('#localForm button, #localPathForm button, #githubForm button')];
  buttons.forEach(button=>button.disabled=true);
  try {
    await run(async()=>{
      await confirmInstall(await task());
    });
  } finally {
    buttons.forEach(button=>button.disabled=false);
    installing=false;
  }
}

function uploadPackage(file, key, paint) {
  return new Promise((resolve,reject)=>{
    const upload=new XMLHttpRequest();
    upload.open('POST',assistant+'/upload');
    upload.setRequestHeader('Content-Type','application/zip');
    upload.setRequestHeader(transferHeader,key);
    paint('upload',0,file.size);
    upload.upload.onprogress=event=>paint('upload',event.loaded,event.lengthComputable?event.total:file.size);
    // A late upload event must never reset a server-reported extraction percentage.
    upload.upload.onload=()=>paint('upload',file.size,file.size);
    upload.onload=()=>{
      try {
        const result=JSON.parse(upload.responseText);
        if(upload.status<200||upload.status>=300)throw Error(result.error||'插件上传失败');
        resolve(result);
      }catch(error){reject(error);}
    };
    upload.onerror=()=>reject(Error('插件上传连接中断，请重试'));
    upload.onabort=()=>reject(Error('插件上传已取消'));
    upload.send(file);
  });
}

async function browse(url) {
  const index = await request(market + '/browse', {url});
  activeCatalog=index;
  activeSource=url;
  $('pluginCategory').replaceChildren(new Option('全部分类',''));
  for(const category of new Set([...categories,...index.plugins.map(plugin=>plugin.category).filter(Boolean)])){
    $('pluginCategory').add(new Option(category,category));
  }
  renderCatalog();
}

function renderCatalog() {
  if(!activeCatalog)return;
  const index=activeCatalog;
  const url=activeSource;
  const search=$('searchPlugins').value.trim().toLocaleLowerCase();
  const category=$('pluginCategory').value;
  const engine=$('pluginEngine').value;
  $('offers').replaceChildren(node('h2', index.title));
  let count=0;
  for (const plugin of index.plugins) {
    if(engine&&plugin.engines?.length&&!plugin.engines.includes(engine))continue;
    const favorite=favorites.some(entry=>entry.url===url&&entry.id===plugin.id);
    if(category&&plugin.category!==category)continue;
    if($('favoritesOnly').checked&&!favorite)continue;
    if(search&&![plugin.name,plugin.id,plugin.author,plugin.description].join(' ').toLocaleLowerCase().includes(search))continue;
    count++;
    const card = node('article', '');
    const select = document.createElement('select');
    select.setAttribute('aria-label', plugin.name + '版本');
    for (const version of plugin.versions) {
      const option = new Option(version.version + (version.compatible ? '' : ' · 不兼容'), version.version);
      option.disabled = !version.compatible;
      select.add(option);
    }
    const recommended = plugin.versions.find(version => version.compatible);
    if (recommended) select.value = recommended.version;
    const install = button('检查安装包', async () => {
      const version = plugin.versions.find(entry => entry.version === select.value);
      await confirmInstall(await request(market + '/inspect', {url, id: plugin.id, version: version.version, commit: version.commit}));
    });
    install.disabled = !recommended;
    card.append(node('h3', plugin.name), node('p', types[plugin.kind]), select, install);
    card.append(node('p',plugin.engines?.length?'适用车型：'+plugin.engines.join(' / '):'车型兼容性未声明'));
    const details=node('details','');
    details.append(node('summary','详情'),node('p',plugin.description||'暂无说明'),
      node('p',plugin.author?'作者 '+plugin.author:''),node('p',plugin.category||'未分类'));
    for(const version of plugin.versions){
      details.append(node('p',[version.version,version.requires_host,version.github_url,version.commit].join(' · ')));
    }
    card.append(button(favorite?'取消收藏':'收藏',async()=>{
      const result=await request(market+'/favorite',{url,id:plugin.id,selected:!favorite});
      favorites=result.favorites;
      renderCatalog();
    }),details);
    $('offers').append(card);
  }
  if (!count) $('offers').append(node('p', '此索引没有可列出的插件。'));
}

async function refresh() {
  const state = await request(market);
  favorites=state.favorites||[];
  activeCatalog=null;
  $('sources').replaceChildren();
  $('offers').replaceChildren();
  for (const source of state.sources) {
    const row = node('li', source.title + ' ');
    row.append(button('浏览', async () => { await browse(source.url); navigateTo('discover'); }), button('移除来源', async () => {
      await request(market + '/remove', {url: source.url});
      await refresh();
    }));
    $('sources').append(row);
    $('offers').append(button('浏览 ' + source.title, () => browse(source.url)));
  }
  if (!state.sources.length) $('offers').append(node('p', '尚未添加索引。可在“索引来源”添加索引后浏览插件。'));
  const installed = new Map(state.installed.map(plugin => [plugin.id, plugin]));
  installedPlugins=installed;
  const host=await request('/api/plugins/host/v1');
  const scenes=await request('/api/plugin-scenes');
  $('pluginLogs').textContent=[...(host.logs||[]).map(row=>`[${row.plugin}] ${row.message}`),
    ...(host.errors||[]).map(row=>`[${row.plugin}] ${row.error}`)].join('\n')||'暂无日志';
  const hostIndex=new Map(host.plugins.map(plugin=>[plugin.id,plugin]));
  $('installedRows').replaceChildren();
  for (const id of new Set([...installed.keys(), ...Object.keys(state.receipts)])) {
    const plugin = installed.get(id);
    const receipt = Object.hasOwn(state.receipts, id) ? state.receipts[id] : null;
    const row = node('article', '');
    row.append(node('h3', plugin?.name || id),
      node('p', [plugin ? types[plugin.kind] : '已卸载', receipt?.version || hostIndex.get(id)?.version].filter(Boolean).join(' · ')));
    if (receipt && !plugin) row.append(button('重装固定版本', async () => confirmInstall(await request(market + '/reinstall', {id}))));
    if(plugin?.kind==='code'){
      const running=hostIndex.get(id);
      row.append(node('p',running?.schema==='gatecar.plugin.v2'?'V2 服务插件：使用声明式依赖注入':
        running?.permissions?'声明的 API 权限：'+(running.permissions.join('、')||'无'):'旧版插件：未限制宿主 API'));
      if(running?.permission_warnings?.length)row.append(node('p',running.permission_warnings.join('；')));
      row.append(node('p',running?.requires?.engines?.length?'适用车型：'+running.requires.engines.join(' / '):'未限制车型'));
      if(running?.compatibility_errors?.length)row.append(node('p',running.compatibility_errors.join('；')));
      if(running?.assembly_required)row.append(node('p','新增车型、场地、传感器或控制器服务需加入应用配置并重启；启用插件不会自动切换当前会话。'));
      row.append(node('p',running?.error|| (running?.enabled?'已启用':'已停用')));
      for(const scene of scenes.scenes.filter(scene=>scene.provider===id)){
        row.append(node('p','场地：'+scene.name+(scene.selected?' · 当前使用':'')+(scene.error?' · '+scene.error:'')));
        const load=button('载入场地',async()=>{
          await request('/api/plugin-scenes/select',{service:scene.service});
          changes.postMessage('changed');await refresh();
        });
        load.disabled=!scene.compatible||scene.selected;row.append(load);
        if(scene.warnings?.length)row.append(node('p',scene.warnings.join('；')));
      }
      row.append(button(running?.enabled?'停用':'启用',async()=>{
        const result=await request('/api/plugins/host/v1/'+(running?.enabled?'disable':'enable'),{id});
        changes.postMessage('changed');
        const changed=result.plugins.find(entry=>entry.id===id);
        await refresh();
        if(changed?.error)throw Error(changed.error);
      }));
      row.append(button('重新加载',async()=>{
        try { await request('/api/plugins/host/v1/reload',{id}); }
        finally { changes.postMessage('changed');await refresh(); }
      }));
    }
    if(receipt)row.append(node('p','来源：'+(receipt.github_url||receipt.url||'市场索引')+(receipt.commit?' · 提交 '+receipt.commit:'')));
    else if(plugin)row.append(node('p','来源：本机或直接导入（未验证发布者签名）'));
    if (plugin) row.append(button('卸载', async () => {
      if (!window.confirm('卸载「' + plugin.name + '」？')) return;
      await request('/api/plugins/v1/remove', {id});
      changes.postMessage('changed');
      await refresh();
    }));
    $('installedRows').append(row);
  }
  if (!$('installedRows').children.length) $('installedRows').append(node('p', '暂无已安装插件。'));
}

document.querySelector('.plugin-market nav').addEventListener('click', event => {
  const tab = event.target.closest('[data-market-target]');
  if (tab) showSection(tab.dataset.marketTarget);
});
document.addEventListener('gatecar:market-section', event => showSection(event.detail));
$('sourceForm').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const url = $('sourceUrl').value.trim();
    await request(market + '/add', {url});
    $('sourceUrl').value = '';
    await refresh();
    await browse(url);
    navigateTo('discover');
  });
};
$('githubForm').onsubmit = event => {
  event.preventDefault();
  inspectAndInstall(async () => {
    const github_url = $('githubUrl').value.trim();
    const result = await request(assistant + '/inspect', {github_url});
    return {...result, github_url};
  });
};
$('localForm').onsubmit=event=>{
  event.preventDefault();
  const file=$('localPackage').files[0];
  if(file)inspectAndInstall(()=>withProgress('upload',(key,paint)=>uploadPackage(file,key,paint)));
};
$('localPathForm').onsubmit=event=>{
  event.preventDefault();
  inspectAndInstall(()=>request(assistant+'/local',{path:$('localPath').value.trim()}));
};
$('checkUpdates').onclick=()=>run(async()=>{
  $('checkUpdates').disabled=true;
  try{
    const result=await request(market+'/updates',{});
    $('updateRows').replaceChildren();
    for(const update of result.updates){
      const row=node('article','');
      row.append(node('h3',update.name),node('p',update.current+' → '+update.version),
        button('检查更新包',async()=>{
          const checked=await request(market+'/inspect',update);
          if (await confirmInstall(checked)) row.remove();
        }));
      if (update.kind === 'code') row.append(button('完整下载',async()=>{
        const checked=await request(market+'/inspect',{...update,full:true});
        if (await confirmInstall(checked)) row.remove();
      }));
      $('updateRows').append(row);
    }
    for(const error of result.errors)$('updateRows').append(node('p',error.url+' '+error.error));
    if(!result.updates.length&&!result.errors.length)$('updateRows').append(node('p','已是索引中最新的兼容版本。'));
  }finally{$('checkUpdates').disabled=false;}
});
$('searchPlugins').oninput=renderCatalog;
$('pluginCategory').onchange=renderCatalog;
$('pluginEngine').onchange=renderCatalog;
$('favoritesOnly').onchange=renderCatalog;
run(refresh);
