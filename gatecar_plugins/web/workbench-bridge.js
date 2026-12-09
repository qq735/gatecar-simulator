(() => {
  const origin=document.body.dataset.pluginHostOrigin;
  if(!origin||window.parent===window)return;
  const routes={'/':'simulation','/index.html':'simulation','/hardware.html':'hardware',
    '/replay.html':'replay','/plugins/marketplace.html':'market'};
  document.addEventListener('click',event=>{
    const link=event.target.closest('a[href]');if(!link||link.hasAttribute('download'))return;
    const url=new URL(link.href,location.href),route=routes[url.pathname];
    if(url.origin!==location.origin||!route)return;
    event.preventDefault();window.parent.postMessage({type:'gatecar:navigate',route},origin);
  });
  window.addEventListener('message',event=>{
    if(event.origin!==origin||event.source!==window.parent||event.data?.type!=='gatecar:workbench')return;
    const message=event.data;
    if(window.__gatecarHosted){
      const action=message.action;
      if(action==='navigate')void window.__gatecarHosted.navigate(message.page,message.section);
      else if(action==='vehicle')void window.__gatecarHosted.vehicle(message.model);
      else if(action==='pause')void window.__gatecarHosted.pause();
      return;
    }
    if(message.action!=='navigate')return;
    if(message.section==='installed')document.querySelector('#showInstalled')?.click();
    else if(message.section==='discover')document.querySelector('#showDiscover')?.click();
    else if(message.section==='sources'){
      document.querySelector('#showDiscover')?.click();
      const form=document.querySelector('#sourceForm');
      if(form){form.closest('details').open=true;form.scrollIntoView({block:'start'});}
    }
  });
})();
