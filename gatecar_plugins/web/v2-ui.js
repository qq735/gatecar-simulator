// V2 frontend lifecycle. Each mount owns subscriptions, listeners and timers.
export function createUIHost({root, request = fetchJSON, loadModule = url => import(url), onShellChanged = () => location.reload(), onError = console.error}) {
  const mounts = new Map();
  const events = new Map();
  let closed = false;
  let shell = null;
  let refreshNumber = 0;

  function emit(type, payload) {
    for (const listener of [...(events.get(type) || [])]) {
      try { listener(payload); } catch (error) { onError(error); }
    }
  }
  function dispose(record) {
    if (record.closed) return;
    record.closed = true;
    record.abort.abort();
    for (const cleanup of record.cleanups.splice(0).reverse()) {
      try { cleanup(); } catch (error) { onError(error); }
    }
    record.element.remove();
  }
  function targetFor(slot) {
    let target = [...root.querySelectorAll('[data-ui-slot]')].find(node => node.dataset.uiSlot === slot);
    if (!target) {
      target = document.createElement('section');
      target.dataset.uiSlot = slot;
      root.append(target);
    }
    return target;
  }
  async function mount(row) {
    const descriptor = row.descriptor;
    const element = document.createElement('section');
    element.dataset.uiService = row.service;
    element.setAttribute('aria-label', descriptor.title);
    const record = {generation: row.generation, element, cleanups: [], abort: new AbortController(), closed: false};
    mounts.set(row.service, record);
    targetFor(descriptor.slot || 'panels').append(element);
    const own = cleanup => {
      if (typeof cleanup !== 'function') throw Error('cleanup must be a function');
      if (record.closed) cleanup();
      else record.cleanups.push(cleanup);
      return cleanup;
    };
    const context = {
      element, service: row.service, generation: row.generation, signal: record.abort.signal,
      cleanup: own,
      emit(type, payload) {
        if (record.closed) throw Error('UI registration expired');
        emit(type, payload);
      },
      async get(path) {
        if (record.closed) throw Error('UI registration expired');
        const result = await request(path, {signal: record.abort.signal});
        if (record.closed) throw Error('UI registration expired');
        return result;
      },
      subscribe(type, listener) {
        if (record.closed) throw Error('UI registration expired');
        if (!events.has(type)) events.set(type, new Set());
        events.get(type).add(listener);
        const remove = () => { events.get(type)?.delete(listener); if (!events.get(type)?.size) events.delete(type); };
        own(remove);
        return remove;
      },
      listen(target, type, listener, options) {
        if (record.closed) throw Error('UI registration expired');
        target.addEventListener(type, listener, options);
        return own(() => target.removeEventListener(type, listener, options));
      },
      interval(callback, milliseconds) {
        if (record.closed) throw Error('UI registration expired');
        const timer = setInterval(callback, milliseconds);
        return own(() => clearInterval(timer));
      },
      async command(name, payload = {}) {
        if (record.closed) throw Error('UI registration expired');
        const result = await request('/api/commands/' + encodeURIComponent(name), {
          method: 'POST', signal: record.abort.signal,
          body: JSON.stringify({...payload, _ui: {service: row.service, generation: row.generation}})
        });
        if (record.closed) throw Error('UI registration expired');
        const state = result?.engine ? result : result?.result?.engine ? result.result : null;
        if (state) emit('state', state);
        return result;
      }
    };
    try {
      if (descriptor.legacy) {
        const frame = document.createElement('iframe');
        frame.title = descriptor.title;
        frame.setAttribute('sandbox', 'allow-scripts allow-downloads');
        frame.src = descriptor.entry;
        element.append(frame);
        // Keep the V1 origin-null iframe protocol and per-plugin command scope.
        // The bridge is useful when a compatibility transport serves V1 routes.
        const legacyId = new URL(descriptor.entry, location.href).searchParams.get('id');
        const receive = async event => {
          if (event.source !== frame.contentWindow || event.origin !== 'null' || record.closed) return;
          const message = event.data;
          if (!message || typeof message.requestId !== 'string') return;
          try {
            let result;
            if (message.type === 'gatecar:state') result = await request('/api/plugin-state');
            else if (message.type === 'gatecar:command') {
              if (typeof message.id !== 'string' || !message.id.startsWith(legacyId.split('/')[0] + '/')) throw Error('面板只能调用所属插件的命令');
              result = await request('/api/plugin-command', {method: 'POST', signal: record.abort.signal, body: JSON.stringify({id: message.id, args: message.args})});
            } else return;
            if (!record.closed) frame.contentWindow?.postMessage({requestId: message.requestId, result}, '*');
          } catch (error) {
            if (!record.closed) frame.contentWindow?.postMessage({requestId: message.requestId, error: error.message}, '*');
          }
        };
        context.listen(window, 'message', receive);
        return;
      }
      const module = await loadModule(descriptor.entry);
      if (record.closed || closed || mounts.get(row.service) !== record) return;
      if (typeof module.mount !== 'function') throw Error('UI module requires mount(context)');
      // Register module lifecycle before awaiting mount: a module that partially
      // mounts and throws must still release its externally owned resources.
      if (typeof module.unmount === 'function') own(() => module.unmount(context));
      const cleanup = await module.mount(context);
      if (typeof cleanup === 'function') own(cleanup);
      if (record.closed || closed || mounts.get(row.service) !== record) return;
      if (typeof module.on_sim_event === 'function') context.subscribe('state', module.on_sim_event);
      if (typeof module.on_time_scrub === 'function') context.subscribe('time.scrub', module.on_time_scrub);
    } catch (error) {
      dispose(record);
      if (mounts.get(row.service) === record) mounts.delete(row.service);
      if (error.name !== 'AbortError') onError(error);
    }
  }
  async function refresh(catalog = null) {
    const number = ++refreshNumber;
    catalog ||= await request('/api/ui');
    if (closed || number !== refreshNumber) return;
    const selectedShell = catalog.contributions.find(row => row.descriptor.kind === 'shell');
    const nextShell = selectedShell ? `${selectedShell.service}:${selectedShell.generation}` : null;
    if (shell !== null && shell !== nextShell) {
      close();
      onShellChanged();
      return;
    }
    shell = nextShell;
    const current = new Map(catalog.contributions.filter(row => row.descriptor.kind !== 'shell').map(row => [row.service, row]));
    for (const [service, record] of mounts) {
      if (current.get(service)?.generation !== record.generation) {
        dispose(record);
        mounts.delete(service);
      }
    }
    await Promise.all([...current].filter(([service]) => !mounts.has(service)).map(([, row]) => mount(row)));
  }
  function close() {
    if (closed) return;
    closed = true;
    ++refreshNumber;
    for (const record of mounts.values()) dispose(record);
    mounts.clear();
    events.clear();
  }
  return {refresh, emit, close, diagnostics: () => ({mounts: mounts.size, subscriptions: [...events.values()].reduce((n, set) => n + set.size, 0), closed})};
}

export async function fetchJSON(url, options = {}) {
  const response = await fetch(url, {headers: {'Content-Type': 'application/json'}, ...options});
  const data = await response.json();
  if (!response.ok) {
    const error = Error(data.error || 'Request failed');
    error.code = data.code;
    error.status = response.status;
    throw error;
  }
  return data;
}

function restoreCachedDocument(event) {
  if (event.persisted) location.reload();
}

export async function boot(root = document.querySelector('[data-ui-root]')) {
  if (!root) throw Error('UI root missing');
  const errorOutput = document.querySelector('[data-ui-error]');
  const host = createUIHost({root, onError: error => { if (errorOutput) errorOutput.textContent = error.message; else console.error(error); }});
  let stopped = false;
  let timer;
  let failures = 0;
  let pollMessage = '';
  // One polling loop, never overlapping requests. Telemetry transports may
  // replace it with host.emit('state', packet) and invalidation notifications.
  async function poll() {
    try {
      await host.refresh();
      if (!stopped) host.emit('state', await fetchJSON('/api/state'));
      failures = 0;
      if (errorOutput && errorOutput.textContent === pollMessage) errorOutput.textContent = '';
      pollMessage = '';
    } catch (error) {
      failures++;
      pollMessage = '连接暂时中断，正在重试：' + error.message;
      if (!stopped && errorOutput) errorOutput.textContent = pollMessage;
    } finally {
      if (!stopped) timer = setTimeout(poll, Math.min(4000, 500 * 2 ** Math.min(failures, 3)));
    }
  }
  function close() {
    if (stopped) return;
    stopped = true;
    clearTimeout(timer);
    window.removeEventListener('pagehide', close);
    host.close();
  }
  window.addEventListener('pagehide', close);
  // Cached documents retain a disposed host. Rebuild registrations on return;
  // pagehide already paused the session, so restoring does not resume it.
  window.addEventListener('pageshow', restoreCachedDocument);
  window.__gatecarV2 = host;
  await poll();
  return {host, close};
}
