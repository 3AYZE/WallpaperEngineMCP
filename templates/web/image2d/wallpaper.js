(() => {
  'use strict';
  const planes = ['particles-back','particles-mid','particles'].map(id => document.getElementById(id));
  const contexts = planes.map(canvas => canvas.getContext('2d', {alpha:true}));
  const layers = [...document.querySelectorAll('.image-layer')];
  const root = document.documentElement;
  const defaults = {
    particles:true, particlecount:55, parallax:true, idle:true,
    motionspeed:1, effectintensity:1, rain:false, snow:false, dust:true, mist:false,
    glow:.66, brightness:.93, saturation:.88, audioreactive:false,
    quality:2, maxfps:60, parallaxintensity:1, reducedmotion:false
  };
  const settings = {...defaults};
  const bounds = {
    particlecount:[0,180], motionspeed:[0,3], effectintensity:[0,2],
    glow:[0,1], brightness:[.5,1.5], saturation:[0,2],
    quality:[1,3], maxfps:[15,60], parallaxintensity:[0,2]
  };
  const motionMedia = matchMedia('(prefers-reduced-motion: reduce)');
  const reducedMotion = () => motionMedia.matches || settings.reducedmotion;
  let width = 1, height = 1, dpr = 1, frame = 0, last = 0, audio = 0, lastAudio = 0;
  let targetX = 0, targetY = 0, moveX = 0, moveY = 0, seed = 25117;
  let particles = [], pending = false, lastDrawMs = 0, maxDrawMs = 0;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  const particleLimit = () => {
    if (!settings.particles || settings.effectintensity <= 0 || reducedMotion()) return 0;
    const qualityLimit = [0,45,100,180][settings.quality];
    return Math.min(qualityLimit, Math.max(0, Math.round(settings.particlecount)));
  };
  function refill() {
    const count = particleLimit();
    while (particles.length < count) {
      particles.push({
        x:random() * width, y:random() * height,
        size:.65 + random() * 2, speed:.65 + random() * 1.4,
        phase:random() * Math.PI * 2,
        plane:Math.min(2,Math.floor(random()*3)), alpha:.45+random()*.55
      });
    }
    particles.length = count;
  }
  function resize() {
    width = Math.max(1, window.innerWidth);
    height = Math.max(1, window.innerHeight);
    // Shared GPU/CPU pixel budget across three effect canvases, including at 4K.
    const budget = [0,2000000,4000000,7000000][settings.quality];
    dpr = Math.min(window.devicePixelRatio || 1, Math.sqrt(budget/(width*height*planes.length)));
    for (let i=0;i<planes.length;i++) {
      planes[i].width = Math.max(1,Math.round(width*dpr));
      planes[i].height = Math.max(1,Math.round(height*dpr));
      contexts[i].setTransform(dpr,0,0,dpr,0,0);
    }
    planes[0].style.zIndex='0';
    planes[1].style.zIndex=String(Math.max(1,Math.floor(layers.length/2))*20);
    planes[2].style.zIndex=String(Math.max(1,layers.length)*20);
    refill();
  }
  function setProperties(changed) {
    if (!changed || typeof changed !== 'object') return;
    let resized = false;
    for (const key of Object.keys(settings)) {
      if (!Object.prototype.hasOwnProperty.call(changed,key)) continue;
      const entry = changed[key];
      if (!entry || !Object.prototype.hasOwnProperty.call(entry, 'value')) continue;
      if (typeof defaults[key] === 'boolean') {
        if (typeof entry.value === 'boolean') settings[key] = entry.value;
      } else {
        const candidate = Number(entry.value);
        if (!Number.isFinite(candidate)) continue;
        const [low, high] = bounds[key];
        settings[key] = Math.min(high,Math.max(low,candidate));
        if (key === 'particlecount' || key === 'quality' || key === 'maxfps') {
          settings[key] = Math.round(settings[key]);
        }
        if (key === 'quality') resized = true;
      }
    }
    // Only one weather preset is active; scene layers can still provide mist art.
    for (const effect of ['rain','snow','dust','mist']) {
      if (changed[effect]?.value === true) {
        for (const other of ['rain','snow','dust','mist']) if (other !== effect) settings[other] = false;
        break;
      }
    }
    root.style.setProperty('--glow',String(settings.glow));
    root.style.setProperty('--brightness',String(settings.brightness));
    root.style.setProperty('--saturation',String(settings.saturation));
    if (resized) resize();
    else refill();
  }
  window.wallpaperPropertyListener = {applyUserProperties:setProperties};
  // The generated settings mirror project.json defaults even in a plain browser.
  // Wallpaper Engine can still override them through applyUserProperties.
  if (window.__wallpaperInitialProperties) {
    setProperties(Object.fromEntries(Object.entries(window.__wallpaperInitialProperties)
      .map(([key,value]) => [key,{value}])));
  }
  if (motionMedia.addEventListener) motionMedia.addEventListener('change',() => {
    refill(); last = 0;
  });
  if (typeof window.wallpaperRegisterAudioListener === 'function') {
    window.wallpaperRegisterAudioListener(samples => {
      if (!settings.audioreactive || !samples?.length) return;
      let sum = 0;
      const count = Math.min(32,samples.length);
      for (let i=0;i<count;i++) sum += Math.abs(samples[i]);
      audio = Math.min(1,sum/count);
      lastAudio = performance.now();
    });
  }
  window.addEventListener('pointermove',event => {
    const edgeSafe = Math.max(0,Math.min(48,Math.min(width,height)*.05-5));
    targetX = (event.clientX / width - .5) * edgeSafe * 2;
    targetY = (event.clientY / height - .5) * edgeSafe * 2;
  },{passive:true});
  window.addEventListener('resize',resize,{passive:true});
  const schedule = () => {
    if (!pending && !document.hidden) {
      pending = true;
      requestAnimationFrame(animate);
    }
  };
  document.addEventListener('visibilitychange',() => {last = 0; schedule();});
  window.addEventListener('pageshow',() => {last = 0; schedule();});

  function animate(now) {
    pending = false;
    if (document.hidden) {last = 0; return;}
    schedule();
    if (last && now-last < 1000/settings.maxfps - 1) return;
    const started = performance.now();
    const dt = last ? Math.min((now-last)/16.667,3) : 1;
    last = now;
    frame++;
    if (now-lastAudio > 700) audio *= .92;
    const reduced = reducedMotion();
    const ease = 1-Math.exp(-dt*16.667/175);
    const intensity = reduced ? 0 : settings.parallaxintensity;
    moveX += ((settings.parallax ? targetX*intensity : 0)-moveX)*ease;
    moveY += ((settings.parallax ? targetY*intensity : 0)-moveY)*ease;
    root.style.setProperty('--mx',moveX.toFixed(2)+'px');
    root.style.setProperty('--my',moveY.toFixed(2)+'px');
    const idle = !reduced && settings.idle && settings.motionspeed > 0;
    const cycle = now*.00027*settings.motionspeed;
    root.style.setProperty('--idle',
      (idle ? (Math.sin(cycle)+.3*Math.sin(cycle*.57))*3 : 0).toFixed(2)+'px');
    root.style.setProperty('--drift',(idle ? Math.sin(cycle*.71)*2.5 : 0).toFixed(2)+'px');
    root.style.setProperty('--breath',(idle ? 1+Math.sin(cycle*.53)*.0025 : 1).toFixed(5));
    for (const ctx of contexts) ctx.clearRect(0,0,width,height);
    const energy = settings.audioreactive ? audio*.45 : 0;
    const speed = reduced ? 0 : settings.motionspeed*(1+energy);
    if (speed <= 0) return;
    const isRain=settings.rain, isSnow=settings.snow;
    for (const p of particles) {
      const depth = [.35,.66,1][p.plane];
      const ctx = contexts[p.plane];
      const base = isRain ? 7 : isSnow ? 1.1 : settings.mist ? .38 : .8;
      p.y += (isRain || isSnow ? 1 : -1)*p.speed*base*speed*depth*dt;
      p.x += (Math.sin(now*.00038+p.phase)*.2-(isRain ? .6 : 0))*speed*depth*dt;
      if (p.y > height+30) {p.y = -30;p.x=random()*width;}
      if (p.y < -30) {p.y = height+30;p.x=random()*width;}
      if (p.x < -30) p.x = width+30;
      if (p.x > width+30) p.x = -30;
      ctx.globalAlpha = Math.min(1,p.alpha*depth*settings.effectintensity);
      ctx.beginPath();
      if (isRain) {
        ctx.strokeStyle = '#b8d5ef';
        ctx.lineWidth = Math.max(.45,depth);
        ctx.moveTo(p.x,p.y);
        ctx.lineTo(p.x-2*depth,p.y+Math.min(24,p.size*7*depth));
        ctx.stroke();
      } else {
        ctx.fillStyle = settings.mist ? '#afbbc8' : isSnow ? '#f3f6ff' :
          settings.dust ? '#e9caa4' : '#e5eaff';
        ctx.arc(p.x,p.y,p.size*(settings.mist?11:isSnow?1.7:1)*depth,0,Math.PI*2);
        ctx.fill();
      }
    }
    for (const ctx of contexts) ctx.globalAlpha = 1;
    lastDrawMs = performance.now()-started;
    maxDrawMs = Math.max(maxDrawMs,lastDrawMs);
  }
  resize();
  schedule();
  window.__wallpaperDebug = () => ({
    frame,particleCount:particles.length,width,height,audio,
    settings:{...settings},layerCount:document.querySelectorAll('.image-layer').length,
    canvasPixels:planes.reduce((sum,canvas)=>sum+canvas.width*canvas.height,0),
    particlePlanes:particles.reduce((count,p)=>{count[p.plane]++;return count;},[0,0,0]),
    reducedMotion:reducedMotion(),paused:document.hidden,
    renderTimeMs:lastDrawMs,maxRenderTimeMs:maxDrawMs
  });
})();
