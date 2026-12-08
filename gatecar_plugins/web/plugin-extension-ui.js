export function createExtensionUI({api, getState, refresh, loadVehicle}) {
  let inventory = {commands: [], panels: [], themes: [], vehicles: []};
  let appliedTheme = null;
  let appliedVehicle = null;
  const originals = new Map();
  const dialogs = new Map();
  const root = document.getElementById('extensionTools');
  const fail = error => {
    const output = document.getElementById('pluginStatus');
    output.textContent = error.message;
  };
  const invoke = async (id, args) => {
    const result = await api('/api/plugin-command', {id, args});
    await refresh();
    return result;
  };
  function restoreTheme() {
    for (const [key, value] of originals) {
      if (value) document.documentElement.style.setProperty(key, value);
      else document.documentElement.style.removeProperty(key);
    }
    originals.clear();
    appliedTheme = null;
  }
  function openPanel(panel) {
    if (dialogs.has(panel.id)) { dialogs.get(panel.id).focus(); return; }
    const dialog = document.createElement('dialog');
    dialog.className = 'map-editor-dialog';
    dialog.setAttribute('aria-label', panel.title);
    const close = document.createElement('button');
    close.textContent = '关闭';
    close.onclick = () => dialog.close();
    const frame = document.createElement('iframe');
    frame.className = 'map-editor-frame';
    frame.title = panel.title;
    frame.setAttribute('sandbox', 'allow-scripts allow-downloads');
    frame.src = '/api/plugin-panel?id=' + encodeURIComponent(panel.id);
    const send = payload => frame.contentWindow?.postMessage(payload, '*');
    const receive = async event => {
      if (event.source !== frame.contentWindow || event.origin !== 'null') return;
      const request = event.data;
      if (!request || typeof request.requestId !== 'string') return;
      try {
        if (request.type === 'gatecar:state') {
          send({requestId: request.requestId, result: await getState()});
        } else if (request.type === 'gatecar:command') {
          if (!request.id?.startsWith(panel.id.split('/')[0] + '/')) throw Error('面板只能调用所属插件的命令');
          const result = await invoke(request.id, request.args);
          send({requestId: request.requestId, result});
        }
      } catch (error) { send({requestId: request.requestId, error: error.message}); }
    };
    window.addEventListener('message', receive);
    dialog.onclose = () => {
      window.removeEventListener('message', receive);
      dialogs.delete(panel.id);
      dialog.remove();
    };
    dialog.append(close, frame);
    document.body.append(dialog);
    dialogs.set(panel.id, dialog);
    dialog.showModal();
  }
  function action(title, fn) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = title;
    button.onclick = async () => {
      button.disabled = true;
      try { await fn(); } catch (error) { fail(error); }
      finally { button.disabled = false; }
    };
    root.append(button);
  }
  function picker(title, entries, selected, choose) {
    const label = document.createElement('label');
    label.append(document.createTextNode(title));
    const select = document.createElement('select');
    select.add(new Option('本体默认', ''));
    for (const entry of entries) select.add(new Option(entry.title, entry.id));
    select.value = selected || '';
    select.onchange = () => choose(select.value).catch(fail);
    label.append(select);
    root.append(label);
  }
  window.addEventListener('keydown', event => {
    if (event.repeat || event.target.closest?.('input,textarea,select,[contenteditable]')) return;
    const key = [event.ctrlKey ? 'Ctrl' : '', event.altKey ? 'Alt' : '', event.shiftKey ? 'Shift' : '', event.key.toUpperCase()].filter(Boolean).join('+');
    const command = inventory.commands.find(entry => entry.shortcut === key);
    if (command) { event.preventDefault(); invoke(command.id).catch(fail); }
  });
  return {
    async refresh() {
      inventory = await api('/api/plugin-extensions');
      for (const [id, dialog] of dialogs) if (!inventory.panels.some(panel => panel.id === id)) dialog.close();
      if (appliedTheme && !inventory.themes.some(theme => theme.id === appliedTheme)) restoreTheme();
      if (appliedVehicle && !inventory.vehicles.some(vehicle => vehicle.id === appliedVehicle)) {
        await loadVehicle(null); appliedVehicle = null;
      }
      root.replaceChildren();
      for (const panel of inventory.panels) action(panel.title, () => openPanel(panel));
      for (const command of inventory.commands) action(command.title, async () => {
        const result=await invoke(command.id);
        if(result!==undefined){
          let output=root.querySelector('pre');
          if(!output){output=document.createElement('pre');output.style.cssText='max-height:240px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere';root.append(output);}
          output.textContent=JSON.stringify(result,null,2);
        }
      });
      if (inventory.themes.length) picker('主题', inventory.themes, appliedTheme, async id => {
        restoreTheme();
        const theme = inventory.themes.find(entry => entry.id === id);
        if (!theme) return;
        for (const [key, value] of Object.entries(theme.variables)) {
          originals.set(key, document.documentElement.style.getPropertyValue(key));
          document.documentElement.style.setProperty(key, value);
        }
        appliedTheme = theme.id;
      });
      if (inventory.vehicles.length) picker('车模', inventory.vehicles, appliedVehicle, async id => {
        const vehicle = inventory.vehicles.find(entry => entry.id === id);
        await loadVehicle(vehicle?.url || null);
        appliedVehicle = vehicle?.id || null;
      });
      root.closest('details').hidden = !root.children.length;
    }
  };
}
