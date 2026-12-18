(() => {
  'use strict';
  const canvas = document.getElementById('particles');
  const ctx = canvas.getContext('2d', {alpha: true});
  const root = document.documentElement;
  const stars = document.getElementById('stars');
  const settings = {particles: true, particlecount: 36, parallax: true, motionspeed: 1, audioreactive: true, glow: .65};
  let width = 1, height = 1, dpr = 1, particles = [], frame = 0, last = 0, audio = 0, lastAudio = 0;
  let targetX = 0, targetY = 0, moveX = 0, moveY = 0, seed = 411;
  const random = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296; };

  function buildStars() {
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < 125; i++) {
      const star = document.createElement('span');
      star.className = 'star';
      star.style.cssText = `left:${(random() * 100).toFixed(2)}%;top:${(random() * 73).toFixed(2)}%;--size:${(.7 + random() * 1.8).toFixed(2)}px;--alpha:${(.26 + random() * .65).toFixed(2)};--duration:${(3 + random() * 5).toFixed(2)}s;--delay:${(-random() * 7).toFixed(2)}s`;
      fragment.appendChild(star);
    }
    stars.appendChild(fragment);
  }
  function resize() {
    width = Math.max(1, window.innerWidth); height = Math.max(1, window.innerHeight);
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    refill();
  }
  function refill() {
    const count = settings.particles ? Math.min(100, Math.max(0, Math.round(settings.particlecount))) : 0;
    while (particles.length < count) particles.push({x: random() * width, y:random() * height, radius:.8+random()*1.8, speed:.1+random()*.35, phase:random()*6.28});
    particles.length = count;
  }
  function audioListener(samples) {
    if (!settings.audioreactive || !samples || !samples.length) return;
    let sum = 0;
    for (let i = 0; i < Math.min(16, samples.length); i++) sum += Math.abs(samples[i]);
    audio = Math.min(1, sum / Math.min(16, samples.length) * .85);
    lastAudio = performance.now();
  }
  function onProperties(changed) {
    for (const key of Object.keys(settings)) {
      if (!Object.prototype.hasOwnProperty.call(changed, key)) continue;
      const value = changed[key].value;
      settings[key] = typeof settings[key] === 'boolean' ? Boolean(value) : Number(value);
    }
    settings.particlecount = Math.min(100, Math.max(0, settings.particlecount || 0));
    settings.motionspeed = Math.min(3, Math.max(0, settings.motionspeed || 0));
    settings.glow = Math.min(1, Math.max(0, settings.glow || 0));
    root.style.setProperty('--glow', String(settings.glow));
    refill();
  }
  // Register Wallpaper Engine callbacks immediately, outside window.onload.
  window.wallpaperPropertyListener = {applyUserProperties: onProperties};
  if (typeof window.wallpaperRegisterAudioListener === 'function') {
    window.wallpaperRegisterAudioListener(audioListener);
  }
  window.addEventListener('pointermove', (event) => {
    targetX = (event.clientX / width - .5) * 25;
    targetY = (event.clientY / height - .5) * 18;
  }, {passive:true});
  window.addEventListener('resize', resize, {passive:true});
  document.addEventListener('visibilitychange', () => {last = 0;});
  function render(now) {
    requestAnimationFrame(render);
    if (document.hidden) {last = now; return;}
    const dt = last ? Math.min((now-last)/16.667, 3) : 1;
    last = now;
    frame++;
    if (now-lastAudio > 700) audio *= .95;
    else audio += (0-audio) * .015;
    const px = settings.parallax ? targetX : 0, py = settings.parallax ? targetY : 0;
    moveX += (px - moveX) * .04 * dt;
    moveY += (py - moveY) * .04 * dt;
    root.style.setProperty('--mx', `${moveX.toFixed(2)}px`);
    root.style.setProperty('--my', `${moveY.toFixed(2)}px`);
    ctx.clearRect(0, 0, width, height);
    const energy = settings.audioreactive ? audio : 0;
    for (const p of particles) {
      p.y -= p.speed * settings.motionspeed * dt;
      p.x += Math.sin(now * .00035 + p.phase) * .12 * settings.motionspeed * dt;
      if (p.y < -10) {p.y = height + 10; p.x = random() * width;}
      if (p.x < -10) p.x = width + 10;
      if (p.x > width + 10) p.x = -10;
      ctx.beginPath(); ctx.arc(p.x, p.y, p.radius * (1 + energy * .6), 0, Math.PI * 2);
      ctx.fillStyle = `rgba(181,210,255,${(.24 + energy * .35).toFixed(3)})`;
      ctx.fill();
    }
  }
  buildStars(); resize(); requestAnimationFrame(render);
  window.__wallpaperDebug = () => ({frame, particleCount:particles.length, settings:{...settings}, width, height, audio});
})();
