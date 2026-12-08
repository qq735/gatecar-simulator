const rawCanvas=document.getElementById('cameraRawC');
const resultCanvas=document.getElementById('cameraResultC');
const stateLabel=document.getElementById('visionStateC');
const sizeLabel=document.getElementById('cameraSizeC');
let lastFrame;
function clear(canvas){const ctx=canvas.getContext('2d');ctx.clearRect(0,0,canvas.width,canvas.height);}
function draw(canvas,width,height,encoded,channels=1){
 canvas.width=width;canvas.height=height;
 if(!encoded)return false;
 let pixels;
 try{pixels=atob(encoded);}catch{return false;}
 if(pixels.length!==width*height*channels)return false;
 const ctx=canvas.getContext('2d'),image=ctx.createImageData(width,height);
 for(let from=0,to=0;from<pixels.length;from+=channels,to+=4){
  image.data[to]=pixels.charCodeAt(from);image.data[to+1]=pixels.charCodeAt(from+(channels===3?1:0));image.data[to+2]=pixels.charCodeAt(from+(channels===3?2:0));image.data[to+3]=255;
 }
 ctx.putImageData(image,0,0);return true;
}
export function showVision(frame){
 if(!frame){if(lastFrame!==null){clear(rawCanvas);clear(resultCanvas);}lastFrame=null;stateLabel.textContent='编译 C/C++ 后显示相机画面；运行后显示绘图结果。';return;}
 const width=Number(frame.width),height=Number(frame.height);
 if(!Number.isInteger(width)||!Number.isInteger(height)||width<1||height<1||width*height>1000000)return;
 const preview=!frame.raw&&Boolean(frame.preview_raw),raw=preview?frame.preview_raw:frame.raw;
 const debug=!preview&&frame.debug&&(frame.debug.frame_id===undefined||frame.debug.frame_id===frame.frame_id)?frame.debug:null;
 const result=debug?.image_rgb||(debug?.format==='rgb'?debug.data:null);
 const key=[width,height,frame.frame_id,raw,result];
 if(lastFrame&&key.every((value,i)=>lastFrame[i]===value))return;
 lastFrame=key;sizeLabel.textContent=width+' × '+height;
 draw(rawCanvas,width,height,raw);draw(resultCanvas,width,height,result,3);
 const capture=Number.isFinite(frame.capture_time_s)?' · '+frame.capture_time_s.toFixed(3)+' s':'';
 stateLabel.textContent=preview?'当前镜头预览 · 运行后显示算法结果':'第 '+(frame.frame_id||0)+' 帧'+capture+(result?'':' · 暂无绘图结果');
}
