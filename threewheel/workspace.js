import {basicSetup, cpp, EditorState, EditorView, indentWithTab, keymap} from './vendor/codemirror.js';

const get = id => document.getElementById(id);

function upgradeVisionDraft(source) {
  const oldSource = source.replaceAll('\r\n', '\n');
  const include = '#include "vision.h"';
  const entry = /^int find_road\(const uint8_t \*gray, GateCarVisionDebug \*vision\)\n\{\n([\s\S]*?)^\}/m;
  const match = oldSource.match(entry);
  const validFlag = /^[ \t]*vision->image_valid = 1;[ \t]*\n/m;
  const finish = /(^|\n)([ \t]+)return aim;\n$/;
  if (!oldSource.startsWith(include + '\n') || oldSource.includes('gatecar_preview_gray') ||
      oldSource.includes('gatecar_draw_begin') || !match ||
      !match[1].includes('vision->image[') || !validFlag.test(match[1]) || !finish.test(match[1])) {
    return source;
  }

  const body = match[1].replace(validFlag, '')
    .replaceAll(/\bvision->image(?=\[)/g, 'gatecar_preview_gray')
    .replace(finish, (_, lineBreak, indent) => lineBreak + [
      indent + 'gatecar_draw_begin(gatecar_preview_gray);',
      indent + 'gatecar_draw_present();',
      indent + 'return aim;',
      '',
    ].join('\n'));
  const updatedBody = '    static uint8_t gatecar_preview_gray[GATECAR_CAMERA_PIXELS];\n' + body;
  const updated = oldSource.replace(entry, () => match[0].replace(match[1], () => updatedBody));
  return updated.replace(include, include + '\n#include "gatecar_draw.h"');
}

export function createWorkspace(loadTemplate, run, {colorExample = false} = {}) {
  const draftKey = 'gatecar-threewheel-c-workspace-v1';
  const list = get('workspaceFiles');
  const name = get('workspaceName');
  const status = get('editorStatus');
  const compile = get('compileWorkspace');
  const logPanel = get('compileLog');
  const output = get('compileOutput');
  const copyLog = get('copyCompileLog');
  const layout = get('sourceEditor').closest('.editor-layout');
  const fold = document.createElement('button');
  fold.type = 'button';
  fold.setAttribute('aria-controls', 'compileOutput');
  function setFolded(collapsed) {
    // Reuse only the space the log occupied, even for a single diagnostic.
    layout.style.setProperty('--folded-log-height', collapsed ? output.offsetHeight + 'px' : '0px');
    output.hidden = collapsed;
    fold.setAttribute('aria-expanded', String(!collapsed));
    fold.textContent = collapsed ? '展开日志' : '收起日志';
  }
  setFolded(false);
  fold.addEventListener('click', () => {
    setFolded(!output.hidden);
    fold.scrollIntoView({block: 'nearest'});
  });
  copyLog.after(fold);

  const copyStatus = get('copyCompileStatus');
  const fileButtons = ['addFile', 'renameFile', 'deleteFile'].map(get);
  const importButtons = ['importWorkspaceFiles','importWorkspaceFolder','undoWorkspaceImport'].map(get);
  const allFileButtons = [...fileButtons,...importButtons];
  const files = new Map();
  const states = new Map();
  let active, editor, saveTimer, opening, compiling = false, importing = false, beforeImport;
  let logText = '';

  function save() {
    clearTimeout(saveTimer);
    try {
      localStorage.setItem(draftKey, JSON.stringify({active, files: [...files]}));
      return true;
    } catch {
      status.textContent = '此浏览器无法保存草稿。当前页面可以继续编辑和运行。';
      return false;
    }
  }

  function select(path) {
    if (active && editor) states.set(active, editor.state);
    active = path;
    const state = states.get(path) || EditorState.create({
      doc: files.get(path),
      extensions: [
        basicSetup, cpp(), EditorState.tabSize.of(4), keymap.of([indentWithTab]),
        EditorView.contentAttributes.of({'aria-label': '源代码'}),
        EditorView.updateListener.of(update => {
          if (!update.docChanged) return;
          files.set(active, update.state.doc.toString());
          clearTimeout(saveTimer);
          saveTimer = setTimeout(save, 250);
        }),
      ],
    });
    if (editor) editor.setState(state);
    else editor = new EditorView({state, parent: get('sourceEditor')});
    get('editorFileName').textContent = path;
    name.value = path;
    renderFiles();
  }

  function renderFiles() {
    list.replaceChildren();
    for (const path of files.keys()) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = path;
      button.title = path;
      button.setAttribute('aria-pressed', String(path === active));
      button.disabled = compiling || importing;
      button.addEventListener('click', () => { select(path); save(); });
      list.append(button);
    }
  }

  function sourceName() {
    const path = name.value.trim();
    if (!validSourcePath(path)) {
      status.textContent = '输入 .c、.cpp、.h 或 .hpp 文件名，可使用英文目录。SDK 文件名由仿真器保留。';
      return null;
    }
    return path;
  }

  function addFile() {
    const path = sourceName();
    if (!path) return;
    if (files.has(path)) { status.textContent = '已有同名文件。'; return; }
    files.set(path, '');
    select(path);
    save();
    editor.focus();
  }

  function renameFile() {
    const path = sourceName();
    if (!path || path === active) return;
    if (files.has(path)) { status.textContent = '已有同名文件。'; return; }
    files.set(path, files.get(active));
    states.set(path, editor.state);
    files.delete(active);
    states.delete(active);
    active = null;
    select(path);
    save();
    editor.focus();
  }

  function deleteFile() {
    if (files.size <= 1) { status.textContent = '工作区至少需要保留一个文件。'; return; }
    if (!window.confirm('从草稿中删除 ' + active + '？')) return;
    files.delete(active);
    states.delete(active);
    active = null;
    select(files.keys().next().value);
    save();
  }

  const validPath=/^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*\/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:c|cpp|h|hpp)$/;
  const sdkName=/(?:^|\/)(?:abi(?:_v2)?\.c|gatecar_api(?:_v2)?\.h|gatecar_draw\.[ch])$/i;
  function validSourcePath(path){return path.length<=140&&validPath.test(path)&&!sdkName.test(path)&&!path.split('/').some(part=>part.endsWith('.')||/^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?$/i.test(part));}
  function checkFiles(candidate) {
    if(!candidate.size || candidate.size>100)throw Error('工作区最多导入 100 个源码和头文件。');
    const occupied=[];let total=0,sources=0;
    for(const [path,text] of candidate){
      if(!validSourcePath(path))throw Error('文件名不受支持：'+path+'。请使用英文目录和 .c/.cpp/.h/.hpp 文件。');
      const key=path.toLowerCase();
      if(occupied.some(p=>p===key||p.startsWith(key+'/')||key.startsWith(p+'/')))throw Error('文件路径重复或冲突：'+path);
      occupied.push(key);total+=new TextEncoder().encode(text).length;
      if(/\.(?:c|cpp)$/.test(path))sources++;
    }
    if(total>2_000_000)throw Error('源码总量超过 2 MB，请选择需要调试的源码目录。');
    if(sources>30)throw Error('工作区最多编译 30 个 .c/.cpp 文件，请移除生成目录或无关程序。');
    return sources;
  }

  function replaceFiles(next,preferred) {
    active=null;states.clear();files.clear();
    for(const [path,text] of next)files.set(path,text);
    select(files.has(preferred)?preferred:files.keys().next().value);
  }

  async function readSource(file) {
    const bytes=new Uint8Array(await file.arrayBuffer());let decoder,converted=false;
    if(bytes[0]===255&&bytes[1]===254){decoder=new TextDecoder('utf-16le',{fatal:true});converted=true;}
    else if(bytes[0]===254&&bytes[1]===255){decoder=new TextDecoder('utf-16be',{fatal:true});converted=true;}
    let text;
    if(decoder)text=decoder.decode(bytes);
    else try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}
    catch{ text=new TextDecoder('gb18030',{fatal:true}).decode(bytes);converted=true; }
    if(text.includes('\0'))throw Error('文件不是可编辑的文本源码：'+file.name);
    return {text:text.replace(/^\uFEFF/,''),converted};
  }

  async function importSelected(input,folder) {
    const selected=[...input.files];if(!selected.length||compiling||importing)return;
    importing=true;compile.disabled=true;allFileButtons.forEach(b=>b.disabled=true);renderFiles();
    status.textContent='正在读取本机源码…';
    try{
      const incoming=new Map();let skipped=0,converted=0,total=0;
      for(const file of selected){
        const path=folder?file.webkitRelativePath.split('/').slice(1).join('/'):file.name;
        if(!/\.(?:c|cpp|h|hpp)$/.test(path)||sdkName.test(path)||path.split('/').some(p=>['.git','build','dist','.venv','__pycache__'].includes(p))){skipped++;continue;}
        total+=file.size;
        if(total>4_000_000||incoming.size>=100)throw Error('所选源码过多，请选择需要调试的源码目录（最多 100 个文件、转码后 2 MB）。');
        if(incoming.has(path))throw Error('所选文件中有重名文件：'+path+'。请改用导入文件夹保留目录。');
        const source=await readSource(file);incoming.set(path,source.text);converted+=Number(source.converted);
      }
      if(!incoming.size)throw Error('没有可导入的 .c/.cpp/.h/.hpp 文件。SDK 与生成目录会自动跳过。');
      const next=folder?new Map():new Map(files);
      for(const [path,text] of incoming){
        const old=[...next.keys()].find(p=>p.toLowerCase()===path.toLowerCase());
        if(old)next.delete(old);
        next.set(path,text);
      }
      checkFiles(incoming);const sources=checkFiles(next);
      beforeImport={files:new Map(files),active};
      const preferred=[...incoming.keys()].find(p=>/(?:^|\/)controller\.(?:c|cpp)$/.test(p))||[...incoming.keys()].find(p=>/\.(?:c|cpp)$/.test(p))||incoming.keys().next().value;
      replaceFiles(next,preferred);const saved=save();get('undoWorkspaceImport').hidden=false;
      status.textContent=`已导入 ${incoming.size} 个文件${folder?'，保留目录结构并替换工作区':'，已合并到工作区'}。可撤销导入，电脑原文件不会改动。`+(skipped?` 跳过 ${skipped} 个非源码、SDK 或生成文件。`:'')+(converted?` ${converted} 个文件已转为 UTF-8。`:'')+(!sources?' 当前只有头文件，请再导入 .c/.cpp 源文件后编译。':'')+(!saved?' 当前草稿无法保存到浏览器，请保持页面打开。':'');
      showDiagnostics('');
    }catch(error){status.textContent='导入未完成：'+error.message;}
    finally{
      input.value='';importing=false;compile.disabled=false;allFileButtons.forEach(b=>b.disabled=false);renderFiles();
    }
  }

  get('importWorkspaceFiles').addEventListener('click',()=>get('workspaceFileInput').click());
  get('importWorkspaceFolder').addEventListener('click',()=>get('workspaceFolderInput').click());
  get('workspaceFileInput').addEventListener('change',event=>{void importSelected(event.target,false);});
  get('workspaceFolderInput').addEventListener('change',event=>{void importSelected(event.target,true);});
  get('undoWorkspaceImport').addEventListener('click',()=>{
    if(!beforeImport||compiling||importing)return;
    replaceFiles(beforeImport.files,beforeImport.active);beforeImport=null;save();
    get('undoWorkspaceImport').hidden=true;status.textContent='已恢复导入前的工作区。';showDiagnostics('');
  });

  function showDiagnostics(message) {
    logText = message || '';
    setFolded(false);
    output.scrollTop = 0;
    output.replaceChildren();
    copyStatus.textContent = '';
    logPanel.hidden = !logText;
    if (!logText) return;
    for (const line of logText.trimEnd().split(/\r?\n/)) {
      const location = line.match(/^(.+?):(\d+)(?::(\d+))?:/);
      const source = location?.[1].replaceAll('\\', '/').replace(/^\.\//, '');
      if (!source || !files.has(source)) {
        const row = document.createElement('div');
        row.textContent = line;
        output.append(row);
        continue;
      }
      const link = document.createElement('button');
      link.type = 'button';
      link.textContent = line;
      link.addEventListener('click', () => {
        select(source);
        const doc = editor.state.doc;
        const target = doc.line(Math.min(doc.lines, Math.max(1, Number(location[2]))));
        const pos = Math.min(target.to, target.from + Math.max(0, Number(location[3] || 1) - 1));
        editor.dispatch({selection: {anchor: pos}, effects: EditorView.scrollIntoView(pos, {y: 'center'})});
        editor.focus();
      });
      output.append(link);
    }
  }

  copyLog.addEventListener('click', async () => {
    const message = logText;
    if (!message) return;
    try {
      await navigator.clipboard.writeText(message);
      if (logText === message) copyStatus.textContent = '已复制';
    } catch {
      if (logText !== message) return;
      setFolded(false);
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(output);
      selection.removeAllRanges();
      selection.addRange(range);
      copyStatus.textContent = '已选中日志，按 Ctrl+C 复制';
    }
  });

  async function build() {
    if (!editor || compiling || importing) return;
    compiling = true;
    compile.disabled = true;
    allFileButtons.forEach(button => { button.disabled = true; });
    renderFiles();
    status.textContent = '正在编译 C/C++…';
    showDiagnostics('');
    save();
    try {
      const submitted = [...files].map(([path, text]) => ({path, text}));
      const revision = JSON.stringify(submitted);
      const diagnostics = await run(submitted);
      const changed = revision !== JSON.stringify([...files].map(([path, text]) => ({path, text})));
      status.textContent = changed ? '编译成功，正在运行提交的版本；草稿有新改动，请再次编译后生效。' : '编译成功，正在运行仿真。';
      showDiagnostics(diagnostics);
    } catch (error) {
      status.textContent = '编译或启动失败。';
      showDiagnostics(error.message);
    } finally {
      compiling = false;
      compile.disabled = false;
      allFileButtons.forEach(button => { button.disabled = false; });
      renderFiles();
    }
  }

  async function open() {
    if (editor) { editor.requestMeasure(); return; }
    try {
      let draft;
      try { draft = JSON.parse(localStorage.getItem(draftKey)); } catch { /* Use the starter. */ }
      if (draft?.files?.length) {
        for (const [path, text] of draft.files) files.set(path, text);
      } else {
        for (const {path, text} of await loadTemplate()) files.set(path, text);
      }
      const visionSource = files.get('vision.c');
      const updatedVision = typeof visionSource === 'string' ? upgradeVisionDraft(visionSource) : visionSource;
      const migrated = updatedVision !== visionSource;
      if (migrated) files.set('vision.c', updatedVision);
      const preferred = draft?.active ?? (colorExample ? 'vision.c' : 'controller.c');
      select(files.has(preferred) ? preferred : files.keys().next().value);
      compile.disabled = false;
      allFileButtons.forEach(button => { button.disabled = false; });
      status.textContent = colorExample ? '彩色示例使用独立草稿。' : '草稿保存在当前浏览器。';
      if (migrated) {
        status.textContent = '已更新旧版 vision.c 的绘图接口，可以编译并运行。';
        save();
      }
    } catch (error) {
      status.textContent = '无法打开工作区。' + error.message;
    }
  }

  fileButtons.forEach((button, index) => {
    button.disabled = true;
    button.addEventListener('click', [addFile, renameFile, deleteFile][index]);
  });
  compile.addEventListener('click', build);
  window.addEventListener('pagehide', () => { if (editor) save(); });
  return () => {
    opening ||= open().finally(() => { opening = null; });
    return opening;
  };
}
