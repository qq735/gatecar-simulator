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
  const copyStatus = get('copyCompileStatus');
  const fileButtons = ['addFile', 'renameFile', 'deleteFile'].map(get);
  const files = new Map();
  const states = new Map();
  let active, editor, saveTimer, opening, compiling = false;
  let logText = '';

  function save() {
    clearTimeout(saveTimer);
    try {
      localStorage.setItem(draftKey, JSON.stringify({active, files: [...files]}));
    } catch {
      status.textContent = '此浏览器无法保存草稿。当前页面可以继续编辑和运行。';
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
      button.disabled = compiling;
      button.addEventListener('click', () => { select(path); save(); });
      list.append(button);
    }
  }

  function sourceName() {
    const path = name.value.trim();
    const valid = /^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*\/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:c|cpp|h|hpp)$/;
    if (!valid.test(path) || /(?:^|\/)(?:abi(?:_v2)?\.c|gatecar_api(?:_v2)?\.h|gatecar_draw\.[ch])$/i.test(path)) {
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

  function showDiagnostics(message) {
    logText = message || '';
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
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(output);
      selection.removeAllRanges();
      selection.addRange(range);
      copyStatus.textContent = '已选中日志，按 Ctrl+C 复制';
    }
  });

  async function build() {
    if (!editor || compiling) return;
    compiling = true;
    compile.disabled = true;
    fileButtons.forEach(button => { button.disabled = true; });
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
      fileButtons.forEach(button => { button.disabled = false; });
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
      fileButtons.forEach(button => { button.disabled = false; });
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
