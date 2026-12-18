/* Reusable opt-in Web layer renderer; no project-specific artwork or presets. */
(() => {
  "use strict";
  const scene = window.__mcpLayerScene;
  const stage = document.getElementById("mcp-layer-canvas");
  if (!scene || !stage || stage.dataset.initialized) return;
  const projectRoot = new URL("../", document.currentScript.src);
  stage.dataset.initialized = "true";
  const canvas = scene.canvas;
  const layers = new Map();
  const original = new Map();
  const errors = [];
  const durations = [];
  let frames = 0, slowFrames = 0, lastFrame = null;
  let raf = 0, timer = 0, pausedAt = 0, pausedTotal = 0;
  let start = performance.now(), playhead = 0, manual = false;
  let paused = document.hidden, forceQuiet = false;
  let motionEnabled = true, reducedSetting = false;
  let quiet = !!window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (paused) pausedAt = performance.now();
  const warn = (reason, id) => {
    if (errors.length >= 20 || errors.some(e => e.reason === reason && e.id === id)) return;
    errors.push({reason, id});
    console.warn("[WallpaperEngineMCP/runtime] function=render object=" + id +
      " state=warning failed_condition=" + reason +
      " decision=keep_scene fail_reason=" + reason + " check_next=inspect_layer_asset_or_scene");
  };
  function element(tag, cls) {
    const e = document.createElement(tag);
    e.className = cls;
    return e;
  }
  function svgElement(tag) {
    return document.createElementNS("http://www.w3.org/2000/svg", tag);
  }
  function createLayer(layer) {
    const box = element("div", "mcp-layer-element");
    box.dataset.layerId = layer.id;
    box.style.position = "absolute";
    box.style.overflow = "visible";
    let child;
    if (layer.type === "image" || layer.type === "svg") {
      child = element("img", "mcp-layer-image");
      child.src = new URL(layer.source, projectRoot).href;
      child.alt = "";
      child.draggable = false;
      child.addEventListener("error", () => warn("asset_decode_failed", layer.id), {once: true});
    } else if (layer.type === "text") {
      child = element("div", "mcp-layer-text");
      child.textContent = layer.text;
      child.style.whiteSpace = "pre-wrap";
      child.style.fontFamily = layer.fontFamily || "sans-serif";
      child.style.fontWeight = String(layer.fontWeight || 400);
      child.style.color = layer.color || "#ffffff";
      child.style.fontSize = String(layer.fontSize || 32) + "px";
    } else {
      child = svgElement("svg");
      child.classList.add("mcp-layer-shape");
      if (layer.type === "connector") {
        child.setAttribute("viewBox", "0 0 " + canvas.width + " " + canvas.height);
        child.setAttribute("width", String(canvas.width));
        child.setAttribute("height", String(canvas.height));
      } else {
        child.setAttribute("viewBox", "0 0 " + (layer.width || 100) + " " + (layer.height || 100));
        child.setAttribute("width", String(layer.width || 100));
        child.setAttribute("height", String(layer.height || 100));
      }
      const shape = svgElement(layer.shape.kind);
      if (layer.shape.kind === "rect") {
        shape.setAttribute("width", String(layer.width || 100));
        shape.setAttribute("height", String(layer.height || 100));
      } else if (layer.shape.kind === "ellipse") {
        shape.setAttribute("cx", String((layer.width || 100) / 2));
        shape.setAttribute("cy", String((layer.height || 100) / 2));
        shape.setAttribute("rx", String((layer.width || 100) / 2));
        shape.setAttribute("ry", String((layer.height || 100) / 2));
      } else if (layer.type !== "connector") {
        const points = layer.shape.points || [0, 0, layer.width || 100, layer.height || 100];
        ["x1", "y1", "x2", "y2"].forEach((attr, i) => shape.setAttribute(attr, String(points[i])));
      }
      shape.setAttribute("fill", layer.shape.fill || "none");
      shape.setAttribute("stroke", layer.shape.stroke);
      shape.setAttribute("stroke-width", String(layer.shape.strokeWidth));
      child.appendChild(shape);
    }
    box.appendChild(child);
    const info = {layer, box, child, display: layer.text || "", bag: [],
                  textIndex: -1, nextTextAt: layer.dynamicText ? layer.dynamicText.intervalMs : 0};
    layers.set(layer.id, info);
    original.set(layer.id, {x: layer.x || 0, y: layer.y || 0,
      rotation: layer.rotation || 0, scale: layer.scale || 1,
      opacity: layer.opacity === undefined ? 1 : layer.opacity, reveal: 1});
  }
  for (const layer of scene.layers) createLayer(layer);
  // Parents provide linked transforms. A child inherits its parent's translation,
  // rotation, opacity, and scale; a scene validation pass already rejected cycles.
  for (let i = 0; i < scene.layers.length; i++) {
    const layer = scene.layers[i], info = layers.get(layer.id);
    const parent = layer.parentId && layers.get(layer.parentId);
    (parent ? parent.box : stage).appendChild(info.box);
    info.box.style.zIndex = String(i + 1);
  }
  function layout() {
    const safe = canvas.safeArea || [0, 0, 0, 0];
    const w = Math.max(1, innerWidth - safe[1] - safe[3]);
    const h = Math.max(1, innerHeight - safe[0] - safe[2]);
    const factor = (canvas.fit === "cover" ? Math.max : Math.min)(w / canvas.width, h / canvas.height);
    stage.style.width = canvas.width + "px";
    stage.style.height = canvas.height + "px";
    stage.style.left = (safe[3] + w / 2) + "px";
    stage.style.top = (safe[0] + h / 2) + "px";
    stage.style.transform = "translate(-50%, -50%) scale(" + factor + ")";
    return factor;
  }
  let scaleFactor = layout();
  addEventListener("resize", () => {
    scaleFactor = layout();
    render(playhead);
  }, {passive: true});
  function ease(t, kind) {
    if (kind === "step") return t >= 1 ? 1 : 0;
    if (kind === "easeIn") return t * t;
    if (kind === "easeOut") return 1 - (1 - t) * (1 - t);
    if (kind === "easeInOut") return t * t * (3 - 2 * t);
    return t;
  }
  function pose(info, ms) {
    const base = original.get(info.layer.id);
    if (quiet || forceQuiet) {
      const frames = info.layer.keyframes || [];
      if (!frames.length) return base;
      return {...base, ...frames[frames.length - 1]};
    }
    const frames = info.layer.keyframes || [];
    if (!frames.length) return base;
    const last = frames[frames.length - 1].atMs;
    const t = info.layer.loop && last > 0 ? ms % last : ms;
    let previous = {atMs: 0, ...base};
    for (const frame of frames) {
      if (t < frame.atMs) {
        const k = frame.atMs === previous.atMs ? 1 :
          ease(Math.min(1, Math.max(0, (t - previous.atMs) / (frame.atMs - previous.atMs))),
            frame.ease || "linear");
        const out = {...previous};
        for (const key of ["x", "y", "scale", "rotation", "opacity", "reveal"]) {
          const startValue = previous[key] === undefined ? base[key] : previous[key];
          const nextValue = frame[key] === undefined ? startValue : frame[key];
          out[key] = startValue + (nextValue - startValue) * k;
        }
        return out;
      }
      previous = {...previous, ...frame};
    }
    return {...base, ...previous};
  }
  function apply(info, ms) {
    const layer = info.layer, box = info.box, data = pose(info, ms);
    if (layer.visible === false) {box.style.display = "none"; return;}
    box.style.display = "";
    const anchor = layer.anchor || [0.5, 0.5];
    box.style.width = (layer.type === "connector" ? canvas.width : (layer.width || 100)) + "px";
    box.style.height = (layer.type === "connector" ? canvas.height : (layer.height || 100)) + "px";
    box.style.left = (layer.type === "connector" ? 0 : data.x) + "px";
    box.style.top = (layer.type === "connector" ? 0 : data.y) + "px";
    const ax = layer.type === "connector" ? 0 : anchor[0];
    const ay = layer.type === "connector" ? 0 : anchor[1];
    box.style.transformOrigin = (ax * 100) + "% " + (ay * 100) + "%";
    box.style.transform = "translate(" + (-ax * 100) + "%," +
      (-ay * 100) + "%) rotate(" + data.rotation + "deg) scale(" + data.scale + ")";
    box.style.opacity = String(data.opacity);
    box.style.clipPath = data.reveal === undefined || data.reveal >= 1 ? "none" :
      "inset(0 " + (100 * (1 - data.reveal)) + "% 0 0)";
  }
  function center(id) {
    const info = layers.get(id);
    if (!info) return [0, 0];
    const r = info.box.getBoundingClientRect(), s = stage.getBoundingClientRect();
    return [(r.left + r.width / 2 - s.left) / scaleFactor,
            (r.top + r.height / 2 - s.top) / scaleFactor];
  }
  function connectors() {
    for (const info of layers.values()) {
      if (info.layer.type !== "connector" || info.layer.visible === false) continue;
      const shape = info.layer.shape, from = center(shape.fromId), to = center(shape.toId);
      const line = info.child.firstChild;
      ["x1", "y1", "x2", "y2"].forEach((k, i) =>
        line.setAttribute(k, String(i < 2 ? from[i] : to[i - 2])));
    }
  }
  function render(ms) {
    playhead = ms;
    for (const info of layers.values()) apply(info, ms);
    connectors();
  }
  function nextText(info) {
    const data = info.layer.dynamicText;
    if (!data) return;
    if (!info.bag.length) {
      info.bag = data.values.map((_, i) => i);
      for (let i = info.bag.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [info.bag[i], info.bag[j]] = [info.bag[j], info.bag[i]];
      }
      if (info.bag.length > 1 && info.bag[info.bag.length - 1] === info.textIndex) {
        [info.bag[0], info.bag[info.bag.length - 1]] =
          [info.bag[info.bag.length - 1], info.bag[0]];
      }
    }
    info.textIndex = info.bag.pop();
    info.child.textContent = data.values[info.textIndex];
    info.nextTextAt += data.intervalMs;
  }
  function advanceText(ms) {
    for (const info of layers.values()) {
      if (!info.layer.dynamicText || info.layer.visible === false) continue;
      if (info.nextTextAt > ms) continue;
      // Catch up a bounded number of events after a seek or suspension.
      const interval = info.layer.dynamicText.intervalMs;
      const missed = Math.floor((ms - info.nextTextAt) / interval);
      if (missed > 100) info.nextTextAt += (missed - 100) * interval;
      while (info.nextTextAt <= ms) nextText(info);
    }
  }
  function scheduleText() {
    clearTimeout(timer);
    timer = 0;
    if (paused || manual) return;
    let next = Infinity;
    advanceText(playhead);
    for (const info of layers.values()) {
      if (!info.layer.dynamicText || info.layer.visible === false) continue;
      next = Math.min(next, info.nextTextAt);
    }
    if (next !== Infinity) timer = setTimeout(() => {
      if (!paused) {
        const ms = performance.now() - start - pausedTotal;
        playhead = ms;
        scheduleText();
      }
    }, Math.max(25, next - playhead));
  }
  const hasMotion = scene.layers.some(l => (l.keyframes || []).length > 0);
  const looping = scene.layers.some(l => l.loop && (l.keyframes || []).length > 0);
  const lastMotionMs = Math.max(0, ...scene.layers.map(l =>
    (l.keyframes || []).length ? l.keyframes[l.keyframes.length - 1].atMs : 0));
  const shouldAnimate = () => hasMotion && (looping || playhead < lastMotionMs);
  function tick(now) {
    raf = 0;
    if (paused || manual) return;
    if (lastFrame !== null) {
      const dt = now - lastFrame;
      if (dt > 0 && dt < 1000) {
        durations.push(dt);
        if (durations.length > 120) durations.shift();
        if (dt > 34) slowFrames++;
      }
    }
    lastFrame = now;
    frames++;
    render(Math.max(0, now - start - pausedTotal));
    if (shouldAnimate() && !forceQuiet && !quiet) raf = requestAnimationFrame(tick);
  }
  function resume() {
    if (paused || manual) return;
    if (shouldAnimate() && !forceQuiet && !quiet && !raf) raf = requestAnimationFrame(tick);
    scheduleText();
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !paused) {
      paused = true;
      pausedAt = performance.now();
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      clearTimeout(timer);
      timer = 0;
    } else if (!document.hidden && paused) {
      pausedTotal += performance.now() - pausedAt;
      paused = false;
      lastFrame = null;
      resume();
    }
  });
  const media = window.matchMedia("(prefers-reduced-motion: reduce)");
  function setQuiet(v) {
    quiet = !!v;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    lastFrame = null;
    render(playhead);
    resume();
  }
  if (media.addEventListener) media.addEventListener("change", () => setQuiet(media.matches));
  const listener = window.wallpaperPropertyListener || {};
  const previousApply = listener.applyUserProperties;
  listener.applyUserProperties = function(properties) {
    if (typeof previousApply === "function") previousApply.call(this, properties);
    const motion = properties && properties.motion && properties.motion.value;
    const reduced = properties && properties.reducedmotion && properties.reducedmotion.value;
    if (motion !== undefined) motionEnabled = motion !== "off" && motion !== false;
    if (reduced !== undefined) reducedSetting = !!reduced;
    forceQuiet = !motionEnabled || reducedSetting;
    setQuiet(quiet);
  };
  window.wallpaperPropertyListener = listener;
  window.__mcpLayerRuntime = Object.freeze({
    seek(ms) {
      if (!Number.isFinite(ms) || ms < 0 || ms > 3600000) throw new RangeError("invalid seek time");
      manual = true;
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      clearTimeout(timer);
      timer = 0;
      render(ms);
      advanceText(ms);
      return this.diagnostics();
    },
    resume() {
      if (!manual) return;
      manual = false;
      start = performance.now() - playhead - pausedTotal;
      resume();
    },
    diagnostics() {
      const values = durations.slice().sort((a,b) => a-b);
      return {layers: layers.size, timestampMs: Math.round(playhead), frames,
        meanFrameMs: values.length ? durations.reduce((a,b) => a+b,0) / values.length : null,
        p95FrameMs: values.length ? values[Math.floor(.95 * (values.length-1))] : null,
        slowFrames, assetsFailed: errors.slice(), paused, reducedMotion: quiet || forceQuiet,
        visibleLayers: [...layers.values()].filter(i => i.layer.visible !== false).length,
        pendingTimers: (timer ? 1 : 0) + (raf ? 1 : 0),
        scaleFactor, viewport: [innerWidth, innerHeight],
        memoryBytes: performance.memory ? performance.memory.usedJSHeapSize : null};
    }
  });
  render(0);
  resume();
})();
