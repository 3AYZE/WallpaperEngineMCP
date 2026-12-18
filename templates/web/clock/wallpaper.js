(() => {
  'use strict';
  const canvas=document.getElementById('particles'),ctx=canvas.getContext('2d'),root=document.documentElement,clock=document.getElementById('time'),date=document.getElementById('date');
  const settings={particles:true,glow:.65,seconds:true};
  let width=1,height=1,frame=0,audio=0,lastAudio=0,lastClock='',dots=[],targetX=0,targetY=0,x=0,y=0;
  function resize(){width=Math.max(1,innerWidth);height=Math.max(1,innerHeight);const dpr=Math.min(2,devicePixelRatio||1);canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);dots=Array.from({length:42},(_,i)=>({x:(i*53.7%97)/97*width,y:(i*81.3%101)/101*height}));}
  function updateClock(){const now=new Date();const shown=now.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',...(settings.seconds?{second:'2-digit'}:{})});if(shown!==lastClock){lastClock=shown;clock.textContent=shown;clock.dateTime=now.toISOString();date.textContent=now.toLocaleDateString([], {weekday:'long',month:'long',day:'numeric'});}}
  function apply(changed){for(const key of Object.keys(settings))if(changed[key])settings[key]=typeof settings[key]==='boolean'?Boolean(changed[key].value):Math.max(0,Math.min(1,Number(changed[key].value)||0));root.style.setProperty('--glow',String(settings.glow));lastClock='';updateClock();}
  window.wallpaperPropertyListener={applyUserProperties:apply};
  if(typeof window.wallpaperRegisterAudioListener==='function')window.wallpaperRegisterAudioListener(samples=>{if(!samples?.length)return;audio=Math.min(1,samples.slice(0,16).reduce((v,x)=>v+Math.abs(x),0)/Math.min(16,samples.length));lastAudio=performance.now();});
  window.addEventListener('pointermove',e=>{targetX=(e.clientX/width-.5)*24;targetY=(e.clientY/height-.5)*18;},{passive:true});
  window.addEventListener('resize',resize,{passive:true});
  function render(now){requestAnimationFrame(render);if(document.hidden)return;frame++;x+=(targetX-x)*.06;y+=(targetY-y)*.06;root.style.setProperty('--mx',`${x.toFixed(2)}px`);root.style.setProperty('--my',`${y.toFixed(2)}px`);if(frame%15===0)updateClock();if(now-lastAudio>500)audio*=.96;ctx.clearRect(0,0,width,height);if(settings.particles)for(const dot of dots){ctx.beginPath();ctx.arc(dot.x,dot.y+Math.sin(now*.0003+dot.x)*8,1.2+audio,0,Math.PI*2);ctx.fillStyle=`rgba(172,206,249,${.14+settings.glow*.2})`;ctx.fill();}}
  resize();updateClock();requestAnimationFrame(render);
  window.__wallpaperDebug=()=>({frame,particleCount:settings.particles?dots.length:0,width,height,audio,settings:{...settings},display:clock.textContent});
})();
