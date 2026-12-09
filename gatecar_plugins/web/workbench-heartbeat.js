// This worker follows the document lifetime, independently of 3D rendering.
let stopped=false,timer,request;
async function ping(){
  if(stopped)return;
  request=new AbortController();
  try{await fetch('/api/heartbeat',{cache:'no-store',signal:request.signal});}catch{}
  finally{request=null;if(!stopped)timer=setTimeout(ping,1000);}
}
self.addEventListener('message',event=>{
  if(event.data!=='stop')return;
  stopped=true;clearTimeout(timer);request?.abort();self.close();
});
void ping();
