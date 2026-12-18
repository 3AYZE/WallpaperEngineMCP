(() => {
  'use strict';
  const canvas = document.getElementById('particles');
  const ctx = canvas.getContext('2d');
  const root = document.documentElement;
  const settings = {particles:true, glow:.65, parallax:true};
  let width = 1, height = 1, frame = 0, audio = 0, lastAudio = 0, targetX = 0, targetY = 0, x = 0, y = 0, dots = [];
  function resize() {
    width = Math.max(1,innerWidth); height = Math.max(1,innerHeight);
    const dpr = Math.min(2,devicePixelRatio || 1);
    canvas.width = Math.round(width*dpr); canvas.height = Math.round(height*dpr);
    ctx.setTransform(dpr,0,0,dpr,0,0);
    dots = Array.from({length:56},(_,i)=>({x:(i*97.3%101)/101*width,y:(i*61.9%103)/103*height,r:1+(i%3)}));
  }
  function updateSettings(changed) {
    for(const key of Object.keys(settings)) if(changed[key]) settings[key] = typeof settings[key] === 'boolean' ? Boolean(changed[key].value) : Math.max(0,Math.min(1,Number(changed[key].value) || 0));
    root.style.setProperty('--glow', String(settings.glow));
  }
  window.wallpaperPropertyListener = {applyUserProperties:updateSettings};
  if(typeof window.wallpaperRegisterAudioListener === 'function') window.wallpaperRegisterAudioListener(samples => {
    if (!samples?.length) return;
    audio = Math.min(1,samples.slice(0,16).reduce((sum,v)=>sum+Math.abs(v),0)/Math.min(16,samples.length)); lastAudio=performance.now();
  });
  window.addEventListener('pointermove',e=>{targetX=(e.clientX/width-.5)*60;targetY=(e.clientY/height-.5)*50;},{passive:true});
  window.addEventListener('resize',resize,{passive:true});
  function render(now) {
    requestAnimationFrame(render);
    if(document.hidden) return;
    frame++;
    if(now-lastAudio>500) audio *= .95;
    x+=( (settings.parallax ? targetX:0)-x )*.06;
    y+=( (settings.parallax ? targetY:0)-y )*.06;
    root.style.setProperty('--mx',`${x.toFixed(2)}px`);
    root.style.setProperty('--my',`${y.toFixed(2)}px`);
    ctx.clearRect(0,0,width,height);
    if(!settings.particles) return;
    for(const d of dots){ctx.beginPath();ctx.arc(d.x,d.y+Math.sin(now*.0005+d.x)*8,d.r*(1+audio*.5),0,Math.PI*2);ctx.fillStyle=`rgba(181,209,255,${(.17+settings.glow*.15+audio*.2).toFixed(3)})`;ctx.fill();}
  }
  resize();requestAnimationFrame(render);
  window.__wallpaperDebug = () => ({frame,particleCount:settings.particles?dots.length:0,width,height,audio,settings:{...settings}});
})();
