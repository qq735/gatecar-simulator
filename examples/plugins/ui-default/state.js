export function mount(ctx) {
  const title = document.createElement('h2'); title.textContent = '仿真状态';
  const fields = document.createElement('div'); fields.className = 'state-fields';
  const status = document.createElement('p'); const time = document.createElement('p'); const tick = document.createElement('p');
  fields.append(status, time, tick);
  const details = document.createElement('details'); const summary = document.createElement('summary'); summary.textContent = '完整状态';
  const output = document.createElement('pre'); output.setAttribute('aria-label', '完整状态 JSON'); details.append(summary, output);
  const camera = document.createElement('canvas');camera.width=80;camera.height=60;camera.style.cssText='width:240px;height:180px;image-rendering:pixelated;background:#222';camera.setAttribute('aria-label','相机原生灰度');
  const cameraLabel=document.createElement('p');cameraLabel.textContent='相机灰度';
  ctx.element.append(title, fields, cameraLabel,camera,details);
  const show=value=>{
    status.textContent = '状态：' + (value.state ?? value.status ?? '—');
    time.textContent = '时间：' + (typeof value.time_s === 'number' ? value.time_s.toFixed(3) + ' s' : '—');
    tick.textContent = '步数：' + (value.tick ?? '—');
    output.textContent = JSON.stringify(value, null, 2);
    const pixels=value.engine?.camera_gray;
    if(pixels?.length===4800){const drawing=camera.getContext('2d');const image=drawing.createImageData(80,60);pixels.forEach((pixel,index)=>{image.data[index*4]=pixel;image.data[index*4+1]=pixel;image.data[index*4+2]=pixel;image.data[index*4+3]=255;});drawing.putImageData(image,0,0);}
  };
  ctx.subscribe('state', show);
  ctx.subscribe('time.scrub', packet=>{if(packet?.frame)show(packet.frame);});
}
