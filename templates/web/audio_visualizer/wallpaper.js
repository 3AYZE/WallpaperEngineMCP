(() => {
  'use strict';
  const canvas=document.getElementById('particles'),ctx=canvas.getContext('2d'),root=document.documentElement;
  const settings={particles:true,glow:.65,sensitivity:1};
  const levels=new Float32Array(48);
  let width=1,height=1,frame=0,audio=0,lastAudio=0,targetX=0,targetY=0,x=0,y=0;
  function resize(){width=Math.max(1,innerWidth);height=Math.max(1,innerHeight);const dpr=Math.min(2,devicePixelRatio||1);canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);}
  function apply(changed){for(const key of Object.keys(settings))if(changed[key])settings[key]=typeof settings[key]==='boolean'?Boolean(changed[key].value):Math.max(0,Math.min(key==='sensitivity'?3:1,Number(changed[key].value)||0));root.style.setProperty('--glow',String(settings.glow));}
  window.wallpaperPropertyListener={applyUserProperties:apply};
  function onAudio(samples){if(!samples?.length)return;let sum=0;for(let i=0;i<levels.length;i++){const raw=Math.abs(samples[i%samples.length]||0)*settings.sensitivity;levels[i]=Math.min(1,raw);sum+=levels[i];}audio=sum/levels.length;lastAudio=performance.now();}
  if(typeof window.wallpaperRegisterAudioListener==='function')window.wallpaperRegisterAudioListener(onAudio);
  window.addEventListener('pointermove',e=>{targetX=(e.clientX/width-.5)*32;targetY=(e.clientY/height-.5)*24;},{passive:true});
  window.addEventListener('resize',resize,{passive:true});
  function render(now){requestAnimationFrame(render);if(document.hidden)return;frame++;x+=(targetX-x)*.06;y+=(targetY-y)*.06;root.style.setProperty('--mx',`${x.toFixed(2)}px`);root.style.setProperty('--my',`${y.toFixed(2)}px`);if(now-lastAudio>500){audio*=.975;for(let i=0;i<levels.length;i++)levels[i]*=.975;}ctx.clearRect(0,0,width,height);const gap=Math.max(2,width*.004),bandWidth=Math.max(2,Math.min(20,(width*.72)/levels.length-gap)),start=(width-(bandWidth+gap)*levels.length)/2;for(let i=0;i<levels.length;i++){const idle=.04+.055*Math.sin(now*.001+i*.29)**2;const value=Math.min(1,idle+levels[i]);const h=value*height*.44;const x=start+i*(bandWidth+gap);ctx.fillStyle=`hsla(${195+i/levels.length*75},90%,${58+settings.glow*22}%,.9)`;ctx.fillRect(x,height*.67-h,bandWidth,h);if(settings.particles){ctx.fillStyle='#b0eaff77';ctx.fillRect(x,height*.67-h-9,bandWidth,2);}}}
  resize();requestAnimationFrame(render);
  window.__wallpaperDebug=()=>({frame,particleCount:settings.particles?levels.length:0,width,height,audio,settings:{...settings}});
})();
