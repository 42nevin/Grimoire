// Zero-dependency WAAPI, FLIP/clip-morph, pointer-drag, spring, async wait/spin, number-parts,
// streaming-text, overlay-scrollbar, and canvas ripple primitives.
// Copy only the individual functions a project needs; do not bundle unused helpers.
// Every helper honors prefers-reduced-motion (collapsing spatial motion to opacity-only or instant state)
// and retargets mid-flight interruptions from the element's current computed style.

const SETTLE_THRESHOLD = 0.005;
const ANIM_ID = "ui-motion-primitive";
const DRAG_ANIM_ID = "ui-motion-drag";

export const SPRING_PRESETS = {
  snap: { response: 0.28, bounce: 0.12, usage: "toggles, segmented indicators, checkboxes, small control swaps" },
  glide: { response: 0.42, bounce: 0, usage: "panels, drawers, disclosures, layout settles" },
  flow: { response: 0.5, bounce: 0, usage: "view transitions, large surface moves" },
  pop: { response: 0.32, bounce: 0.32, usage: "small badges, completion ticks, reaction icons only" },
};

export const EASING_TOKENS = {
  out: { easing: "cubic-bezier(0.22, 1, 0.36, 1)", duration: 200 },
  inOut: { easing: "cubic-bezier(0.77, 0, 0.175, 1)", duration: 240 },
  exit: { easing: "cubic-bezier(0.55, 0, 1, 0.45)", duration: 140 },
};

export const prefersReducedMotion = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Compute a sampled CSS `linear(...)` easing string and duration (ms) from natural response (s),
 * bounce [0, 0.95), and initial relative velocity (units of full distance per second toward target).
 * Reserve zero-velocity springs for small elastic accents; use velocity-seeded springs on drag release.
 */
export function spring(response, bounce = 0, velocity = 0) {
  if (!(response > 0)) throw new RangeError("response must be > 0 seconds");
  if (!(bounce >= 0 && bounce < 0.95)) throw new RangeError("bounce must be in [0, 0.95)");
  const omega = (2 * Math.PI) / response;
  const zeta = 1 - bounce;
  const pos = (t) => {
    if (zeta >= 1) return 1 - Math.exp(-omega * t) * (1 + (omega - velocity) * t);
    const wd = omega * Math.sqrt(1 - zeta * zeta);
    return (
      1 -
      Math.exp(-zeta * omega * t) *
        (Math.cos(wd * t) + ((zeta * omega - velocity) / wd) * Math.sin(wd * t))
    );
  };
  let durationSec = 0;
  for (let t = 4; t >= 0; t -= 0.001) {
    if (Math.abs(1 - pos(t)) > SETTLE_THRESHOLD) {
      durationSec = t + 0.001;
      break;
    }
  }
  const samples = Math.min(40, Math.max(12, Math.round((durationSec * 1000) / 16)));
  const pts = [];
  let overshoot = 0;
  for (let i = 0; i <= samples; i++) {
    const val = i === samples ? 1 : Number(pos((durationSec * i) / samples).toFixed(4));
    overshoot = Math.max(overshoot, val - 1);
    pts.push(val);
  }
  const stiffness = Number(((2 * Math.PI) / response) ** 2).toFixed(1);
  const damping = Number(2 * zeta * Math.sqrt(Number(stiffness))).toFixed(2);
  return {
    easing: `linear(${pts.join(", ")})`,
    duration: Math.round(durationSec * 1000),
    stiffness: Number(stiffness),
    damping: Number(damping),
    dampingRatio: Number(zeta.toFixed(4)),
    overshootPct: Number((overshoot * 100).toFixed(1)),
  };
}

export const FEEL = {
  snap: spring(SPRING_PRESETS.snap.response, SPRING_PRESETS.snap.bounce),
  glide: spring(SPRING_PRESETS.glide.response, SPRING_PRESETS.glide.bounce),
  flow: spring(SPRING_PRESETS.flow.response, SPRING_PRESETS.flow.bounce),
  pop: spring(SPRING_PRESETS.pop.response, SPRING_PRESETS.pop.bounce),
  out: EASING_TOKENS.out,
  inOut: EASING_TOKENS.inOut,
  exit: EASING_TOKENS.exit,
};

const pickFeel = (f) => (typeof f === "string" ? FEEL[f] : f) || FEEL.out;

const opacityOnlyFrames = (frames) =>
  frames.map((frame) =>
    "opacity" in frame ? { opacity: frame.opacity, offset: frame.offset } : { offset: frame.offset }
  );

/**
 * Play a WAAPI keyframe sequence while seamlessly retargeting any currently running animation
 * on the same properties from the element's live computed values.
 */
export function play(el, frames, { feel = "out", duration, delay = 0, fill = "both" } = {}) {
  const token = pickFeel(feel);
  let keyframes = prefersReducedMotion() ? opacityOnlyFrames(frames) : frames;
  const previous = el.getAnimations().filter((a) => a.id === ANIM_ID);
  const running = previous.filter((a) => a.playState === "running");
  if (running.length && keyframes.length >= 2) {
    const busy = new Set(
      running.flatMap((a) => (a.effect?.getKeyframes?.() || []).flatMap((k) => Object.keys(k)))
    );
    const cs = getComputedStyle(el);
    const startFrame = { ...keyframes[0] };
    for (const key of Object.keys(keyframes[keyframes.length - 1])) {
      if (key !== "offset" && key !== "easing" && busy.has(key)) {
        startFrame[key] = cs[key];
      }
    }
    keyframes = [startFrame, ...keyframes.slice(1)];
  }
  previous.forEach((a) => a.cancel());
  const anim = el.animate(keyframes, {
    duration: duration ?? token.duration,
    easing: token.easing,
    delay,
    fill,
  });
  anim.id = ANIM_ID;
  return anim.finished.catch(() => {}).then(() => anim);
}

/**
 * Immediate pointer/keyboard tactile press feedback on the independent `scale` property
 * so existing `transform` positioning or hover rules remain untouched.
 */
export function press(el, { scale = 0.97 } = {}) {
  let held = false;
  const down = () => {
    if (held || prefersReducedMotion()) return;
    held = true;
    play(el, [{ scale: "1" }, { scale: String(scale) }], { feel: "out", duration: 95 });
  };
  const up = () => {
    if (!held) return;
    held = false;
    play(el, [{ scale: String(scale) }, { scale: "1" }], { feel: "snap" }).then((anim) => {
      if (anim.playState === "finished") anim.cancel();
    });
  };
  const onKey = (e) => {
    if (e.key !== " " && e.key !== "Enter") return;
    if (e.type === "keyup") up();
    else if (!e.repeat) down();
  };
  const bindings = [
    ["pointerdown", down],
    ["pointerup", up],
    ["pointerleave", up],
    ["pointercancel", up],
    ["blur", up],
    ["keydown", onKey],
    ["keyup", onKey],
  ];
  bindings.forEach(([ev, fn]) => el.addEventListener(ev, fn));
  return () => bindings.forEach(([ev, fn]) => el.removeEventListener(ev, fn));
}

const directionalOffset = (dir, px) =>
  ({ up: `0 ${px}px`, down: `0 ${-px}px`, left: `${px}px 0`, right: `${-px}px 0` })[dir] || "0 0";

export function enter(
  el,
  { from = "up", distance = 8, scale = 0.97, feel = "out", delay = 0, origin } = {}
) {
  if (origin) el.style.transformOrigin = origin;
  el.hidden = false;
  return play(
    el,
    [
      { opacity: 0, translate: directionalOffset(from, distance), scale: String(scale) },
      { opacity: 1, translate: "0 0", scale: "1" },
    ],
    { feel, delay }
  );
}

export async function exit(
  el,
  { to = "down", distance = 4, scale = 0.98, feel = "out", remove = false } = {}
) {
  const enterDuration = pickFeel(feel).duration;
  const exitDuration = Math.min(240, Math.round(enterDuration * 0.65));
  const anim = await play(
    el,
    [
      { opacity: 1, translate: "0 0", scale: "1" },
      { opacity: 0, translate: directionalOffset(to, -distance), scale: String(scale) },
    ],
    { feel: "exit", duration: exitDuration }
  );
  if (anim.playState === "finished") {
    if (remove) el.remove();
    else el.hidden = true;
  }
  return anim;
}

export function stagger(elements, { gap = 40, maxTotal = 280, ...opts } = {}) {
  const list = [...elements];
  const step = list.length > 1 ? Math.min(gap, Math.max(0, maxTotal / (list.length - 1))) : 0;
  return Promise.all(
    list.map((el, idx) => enter(el, { ...opts, delay: (opts.delay || 0) + Math.round(idx * step) }))
  );
}

export function measure(el) {
  const r = el.getBoundingClientRect();
  return { x: r.left, y: r.top, w: r.width, h: r.height, radius: getComputedStyle(el).borderRadius };
}

/**
 * Distortion-guarded FLIP transition. When a content-bearing surface changes aspect ratio
 * by more than 1.25x, automatically switches from non-uniform `scale(sx, sy)` (which squashes
 * text, media, and iframes) to uniform `scale(0.96 -> 1)` + `clip-path: inset(... round ...)`.
 */
export function flip(
  el,
  first,
  { feel = "out", duration = 260, radius = true, scale = true, allowDistort = false } = {}
) {
  const a = first instanceof Element ? measure(first) : first;
  const b = measure(el);
  if (!b.w || !b.h) return Promise.resolve();
  const fx = a.x ?? a.left ?? b.x;
  const fy = a.y ?? a.top ?? b.y;
  const fw = a.w ?? a.width ?? b.w;
  const fh = a.h ?? a.height ?? b.h;
  const dx = fx - b.x;
  const dy = fy - b.y;
  const sx = fw > 0 ? fw / b.w : 1;
  const sy = fh > 0 ? fh / b.h : 1;
  const aspectDrift = sx > 0 && sy > 0 ? Math.max(sx / sy, sy / sx) : 1;
  const hasContent = Boolean(
    el.childElementCount > 0 ||
      (el.textContent || "").trim() ||
      /^(IMG|VIDEO|CANVAS|SVG|IFRAME)$/.test(el.tagName)
  );
  const isSmallDecor = Math.max(b.w, b.h) < 80 || (Math.min(b.w, b.h) < 44 && !hasContent);
  const release = (anim) => {
    if (anim.playState === "finished") anim.cancel();
    return anim;
  };
  if (prefersReducedMotion()) {
    return play(el, [{ opacity: 0 }, { opacity: 1 }], { feel: "out", duration: 120 }).then(release);
  }

  let frames;
  if (scale && !allowDistort && aspectDrift > 1.25 && !isSmallDecor) {
    const cx = fx + fw / 2 - (b.x + b.w / 2);
    const cy = fy + fh / 2 - (b.y + b.h / 2);
    const insetX = Math.max(0, Math.min(b.w * 0.45, (b.w - fw) / 2));
    const insetY = Math.max(0, Math.min(b.h * 0.45, (b.h - fh) / 2));
    const rStart = (radius && a.radius) || b.radius || "0px";
    const rEnd = (radius && b.radius) || "0px";
    const useClip = insetX > 0.5 || insetY > 0.5;
    frames = [
      {
        transformOrigin: "50% 50%",
        transform: `translate(${cx}px, ${cy}px) scale(0.96)`,
        ...(useClip ? { clipPath: `inset(${insetY.toFixed(1)}px ${insetX.toFixed(1)}px round ${rStart})` } : {}),
        ...(radius && !useClip ? { borderRadius: rStart } : {}),
      },
      {
        transformOrigin: "50% 50%",
        transform: "none",
        ...(useClip ? { clipPath: `inset(0px 0px round ${rEnd})` } : {}),
        ...(radius && !useClip ? { borderRadius: rEnd } : {}),
      },
    ];
  } else {
    const fromTransform = scale
      ? `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`
      : `translate(${dx}px, ${dy}px)`;
    frames = [
      { transformOrigin: "0 0", transform: fromTransform, ...(radius ? { borderRadius: a.radius } : {}) },
      { transformOrigin: "0 0", transform: "none", ...(radius ? { borderRadius: b.radius } : {}) },
    ];
  }
  return play(el, frames, { feel, duration }).then(release);
}

/**
 * Morph a trigger rectangle into a target container via `clip-path: inset(... round ...)`
 * so corners and inner typography never stretch during expansion or collapse.
 */
export function morphClip(
  el,
  from,
  { feel = "out", duration = 260, radius = 12, fromRadius = 999, reverse = false } = {}
) {
  const a =
    from instanceof Element
      ? from.getBoundingClientRect()
      : { left: from.x, top: from.y, right: from.x + from.w, bottom: from.y + from.h };
  const b = el.getBoundingClientRect();
  const collapsed = `inset(${a.top - b.top}px ${b.right - a.right}px ${b.bottom - a.bottom}px ${a.left - b.left}px round ${fromRadius}px)`;
  const expanded = `inset(0px 0px 0px 0px round ${radius}px)`;
  if (prefersReducedMotion()) {
    return play(el, reverse ? [{ opacity: 1 }, { opacity: 0 }] : [{ opacity: 0 }, { opacity: 1 }], {
      feel: "out",
      duration: 120,
    });
  }
  const frames = reverse
    ? [{ clipPath: expanded }, { clipPath: collapsed }]
    : [{ clipPath: collapsed }, { clipPath: expanded }];
  return reverse
    ? play(el, frames, { feel: "exit", duration: Math.round(duration * 0.6) })
    : play(el, frames, { feel, duration });
}

export function scrub(section, render, { follow = 0.16, still = 0.45 } = {}) {
  if (prefersReducedMotion()) {
    render(still);
    return () => {};
  }
  let target = 0;
  let current = 0;
  let raf = 0;
  const progress = () => {
    const r = section.getBoundingClientRect();
    const span = r.height - innerHeight;
    return span > 0 ? Math.min(1, Math.max(0, -r.top / span)) : 0;
  };
  const loop = () => {
    current += (target - current) * follow;
    if (Math.abs(target - current) < 0.0005) current = target;
    render(current);
    raf = current === target ? 0 : requestAnimationFrame(loop);
  };
  const onScroll = () => {
    target = progress();
    if (!raf) raf = requestAnimationFrame(loop);
  };
  addEventListener("scroll", onScroll, { passive: true });
  addEventListener("resize", onScroll);
  onScroll();
  render(current);
  return () => {
    removeEventListener("scroll", onScroll);
    removeEventListener("resize", onScroll);
    cancelAnimationFrame(raf);
  };
}

export const rubberBand = (overshootPx, limit = 120) =>
  (overshootPx * limit * 0.55) / (limit + 0.55 * Math.abs(overshootPx));

/**
 * Two-phase pointer drag controller:
 * Phase 1 (Track): direct 1:1 `el.style.translate` writes with asymptotic rubber-band resistance.
 * Phase 2 (Release): 100ms sliding velocity ring buffer (zeroed if finger paused > 80ms) handed
 * directly into a velocity-seeded low-bounce spring toward the nearest snap point.
 */
export function drag(
  el,
  {
    axis = "y",
    min = 0,
    max = 0,
    snaps = null,
    feel = "glide",
    handle = el,
    projectMs = 140,
    onMove,
    onRelease,
    onSettle,
  } = {}
) {
  const coordKey = axis === "x" ? "clientX" : "clientY";
  const toTranslate = (v) => (axis === "x" ? `${v}px 0px` : `0px ${v}px`);
  const readPos = () => {
    const t = getComputedStyle(el).translate;
    if (!t || t === "none") return 0;
    const parts = t.split(" ");
    return parseFloat(parts[axis === "x" ? 0 : 1] ?? "0") || 0;
  };
  const writePos = (v) => {
    el.style.translate = toTranslate(v);
  };
  const stopInFlight = () =>
    el
      .getAnimations()
      .filter((a) => a.id === DRAG_ANIM_ID)
      .forEach((a) => a.cancel());
  const nearestSnap = (v) => snaps.reduce((a, b) => (Math.abs(b - v) < Math.abs(a - v) ? b : a));

  let pos = readPos();
  let pointerId = null;
  let grabCoord = 0;
  let grabPos = 0;
  let moved = false;
  let samples = [];

  if (getComputedStyle(handle).touchAction === "auto") {
    handle.style.touchAction = axis === "x" ? "pan-y" : "pan-x";
  }

  const settle = (to, velocityPxPerMs = 0, animate = true) => {
    const from = readPos();
    stopInFlight();
    pos = to;
    writePos(to);
    const distance = to - from;
    if (!animate || prefersReducedMotion() || Math.abs(distance) < 0.5) {
      onMove?.(to);
      onSettle?.(to);
      return Promise.resolve();
    }
    const preset = SPRING_PRESETS[feel] || SPRING_PRESETS.glide;
    const relVelocity = Math.max(-20, Math.min(40, (velocityPxPerMs * 1000) / distance));
    const curve = spring(preset.response, preset.bounce, relVelocity);
    const anim = el.animate([{ translate: toTranslate(from) }, { translate: toTranslate(to) }], {
      duration: curve.duration,
      easing: curve.easing,
    });
    anim.id = DRAG_ANIM_ID;
    const follow = () => {
      if (anim.playState !== "running") return;
      onMove?.(readPos());
      requestAnimationFrame(follow);
    };
    if (onMove) requestAnimationFrame(follow);
    return anim.finished.then(
      () => {
        onMove?.(to);
        onSettle?.(to);
      },
      () => {}
    );
  };

  const onDown = (e) => {
    if (pointerId !== null || (e.pointerType === "mouse" && e.button !== 0)) return;
    pointerId = e.pointerId;
    try {
      handle.setPointerCapture(pointerId);
    } catch {}
    pos = readPos();
    stopInFlight();
    writePos(pos);
    grabCoord = e[coordKey];
    grabPos = pos;
    moved = false;
    samples = [{ t: e.timeStamp, v: e[coordKey] }];
  };

  const onPointerMove = (e) => {
    if (e.pointerId !== pointerId) return;
    const raw = grabPos + e[coordKey] - grabCoord;
    if (Math.abs(e[coordKey] - grabCoord) > 4) moved = true;
    pos = raw < min ? min - rubberBand(min - raw) : raw > max ? max + rubberBand(raw - max) : raw;
    writePos(pos);
    samples.push({ t: e.timeStamp, v: e[coordKey] });
    while (samples.length > 2 && e.timeStamp - samples[0].t > 100) samples.shift();
    onMove?.(pos);
  };

  const onUpOrCancel = (e) => {
    if (e.pointerId !== pointerId) return;
    try {
      handle.releasePointerCapture(pointerId);
    } catch {}
    pointerId = null;
    if (e.type === "pointercancel") {
      const revertTarget = snaps?.length ? nearestSnap(grabPos) : Math.min(max, Math.max(min, grabPos));
      settle(revertTarget, 0);
      return;
    }
    const first = samples[0];
    const last = samples[samples.length - 1];
    const velocity =
      last.t - first.t > 0 && e.timeStamp - last.t < 80 ? (last.v - first.v) / (last.t - first.t) : 0;
    const projected = pos + velocity * projectMs;
    let target = snaps?.length ? nearestSnap(projected) : Math.min(max, Math.max(min, projected));
    const override = onRelease?.({ pos, velocity, projected, target });
    if (typeof override === "number") target = override;
    if (moved) {
      const swallowClick = (ev) => {
        ev.stopPropagation();
        ev.preventDefault();
      };
      handle.addEventListener("click", swallowClick, { capture: true, once: true });
      setTimeout(() => handle.removeEventListener("click", swallowClick, { capture: true }), 0);
    }
    settle(target, velocity);
  };

  const bindings = [
    ["pointerdown", onDown],
    ["pointermove", onPointerMove],
    ["pointerup", onUpOrCancel],
    ["pointercancel", onUpOrCancel],
  ];
  bindings.forEach(([ev, fn]) => handle.addEventListener(ev, fn));
  return {
    get: () => pos,
    set: (val, animate = true) => settle(val, 0, animate),
    destroy: () => {
      stopInFlight();
      bindings.forEach(([ev, fn]) => handle.removeEventListener(ev, fn));
    },
  };
}

/**
 * DPR-capped 2D canvas radial water refraction ripple (`poke(x, y)` in CSS px).
 * Automatically becomes a zero-cost static image under `prefers-reduced-motion: reduce`.
 */
export function createWaterRipple(
  canvas,
  imageUrl,
  { posX = 0.5, posY = 0.5, dpr = Math.min(2, globalThis.devicePixelRatio || 1), squash = 1 } = {}
) {
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  let base = null;
  let out = null;
  let w = 0;
  let h = 0;
  let raf = 0;
  const waves = [];

  function drawCover(img) {
    w = canvas.width = Math.round(canvas.clientWidth * dpr);
    h = canvas.height = Math.round(canvas.clientHeight * dpr);
    const scale = Math.max(w / img.naturalWidth, h / img.naturalHeight);
    const sw = w / scale;
    const sh = h / scale;
    ctx.drawImage(
      img,
      (img.naturalWidth - sw) * posX,
      (img.naturalHeight - sh) * posY,
      sw,
      sh,
      0,
      0,
      w,
      h
    );
    base = ctx.getImageData(0, 0, w, h);
    out = ctx.createImageData(w, h);
  }

  const ready = new Promise((resolve, reject) => {
    const img = new Image();
    img.decoding = "async";
    img.onload = () => {
      drawCover(img);
      resolve();
    };
    img.onerror = reject;
    img.src = imageUrl;
  });

  function renderFrame(now) {
    const dst = out.data;
    const src = base.data;
    dst.set(src);
    let active = false;
    for (const wv of waves) {
      const elapsed = now - wv.start;
      if (elapsed < 0 || elapsed > wv.duration) continue;
      active = true;
      const k = elapsed / wv.duration;
      const env = (1 - k) * (1 - k) * Math.min(1, elapsed / 140);
      const front = wv.speed * elapsed * dpr;
      const lambda = wv.wavelength * dpr;
      const amp = wv.amp * dpr * env;
      const reach = front + lambda;
      const x0 = Math.max(0, Math.floor(wv.x - reach));
      const x1 = Math.min(w - 1, Math.ceil(wv.x + reach));
      const y0 = Math.max(0, Math.floor(wv.y - reach * squash));
      const y1 = Math.min(h - 2, Math.ceil(wv.y + reach * squash));
      for (let y = y0; y <= y1; y++) {
        const dy = (y - wv.y) / squash;
        for (let x = x0; x < x1; x++) {
          const dx = x - wv.x;
          const r = Math.sqrt(dx * dx + dy * dy) || 1;
          const u = (r - front) / lambda;
          if (u < -3 || u > 1) continue;
          const shape = Math.exp(-(u + 1) * (u + 1));
          const phase = u * Math.PI * 2;
          const disp = amp * Math.sin(phase) * shape * Math.min(1, r / (lambda * 1.2));
          const fx = Math.min(w - 1.001, Math.max(0, x - (dx / r) * disp));
          const fy = Math.min(h - 1.001, Math.max(0, y - (dy / r) * disp * squash));
          const ix = fx | 0;
          const iy = fy | 0;
          const ax = fx - ix;
          const ay = fy - iy;
          const i00 = (iy * w + ix) * 4;
          const i10 = i00 + 4;
          const i01 = i00 + w * 4;
          const i11 = i01 + 4;
          const di = (y * w + x) * 4;
          const highlight = 1 + Math.cos(phase) * shape * env * 0.1;
          for (let c = 0; c < 3; c++) {
            const top = src[i00 + c] + (src[i10 + c] - src[i00 + c]) * ax;
            const bot = src[i01 + c] + (src[i11 + c] - src[i01 + c]) * ax;
            dst[di + c] = Math.min(255, (top + (bot - top) * ay) * highlight);
          }
        }
      }
    }
    ctx.putImageData(out, 0, 0);
    for (let i = waves.length - 1; i >= 0; i--) {
      if (now - waves[i].start > waves[i].duration) waves.splice(i, 1);
    }
    raf = active || waves.length ? requestAnimationFrame(renderFrame) : 0;
  }

  return {
    ready,
    poke(x, y, { amp = 9, wavelength = 22, speed = 0.19, duration = 1500, delay = 0 } = {}) {
      if (!base || prefersReducedMotion()) return;
      waves.push({
        x: x * dpr,
        y: y * dpr,
        amp,
        wavelength,
        speed,
        duration,
        start: performance.now() + delay,
      });
      if (!raf) raf = requestAnimationFrame(renderFrame);
    },
    reset() {
      waves.length = 0;
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      if (base) ctx.putImageData(base, 0, 0);
    },
  };
}

/**
 * Pure cross-product point-in-triangle check for cascading submenu diagonal safe zones.
 * `apex` should be the penultimate pointer position; `nearTop` and `nearBottom` are the
 * two corners of the open submenu's trigger-facing edge.
 */
export function isInsideSafeTriangle(point, apex, nearTop, nearBottom) {
  const cross = (p1, p2, p3) => (p1.x - p3.x) * (p2.y - p3.y) - (p2.x - p3.x) * (p1.y - p3.y);
  const d1 = cross(point, apex, nearTop);
  const d2 = cross(point, nearTop, nearBottom);
  const d3 = cross(point, nearBottom, apex);
  const hasNeg = d1 < 0 || d2 < 0 || d3 < 0;
  const hasPos = d1 > 0 || d2 > 0 || d3 > 0;
  return !(hasNeg && hasPos);
}

/**
 * Size-scaled hover-intent & warm-handoff timer controller for tooltips, hover cards,
 * previews, and cascading submenus (with optional safe-triangle protection).
 */
export function createHoverIntent({
  openDelay = 500,
  closeDelay = 300,
  warmWindow = 400,
  safeDwellMax = 1200,
  isInSafeZone = null,
  onChange,
} = {}) {
  let activeId = null;
  let warmUntil = 0;
  let openTimer = 0;
  let closeTimer = 0;
  let safeTimer = 0;
  const clearAll = () => {
    clearTimeout(openTimer);
    clearTimeout(closeTimer);
    clearTimeout(safeTimer);
    openTimer = closeTimer = safeTimer = 0;
  };
  const commit = (nextId) => {
    clearAll();
    if (activeId === nextId) return;
    if (activeId !== null && nextId === null) warmUntil = performance.now() + warmWindow;
    activeId = nextId;
    onChange?.(activeId);
  };
  return {
    get activeId() {
      return activeId;
    },
    enterTrigger(id, pointerPoint = null) {
      clearTimeout(closeTimer);
      clearTimeout(openTimer);
      clearTimeout(safeTimer);
      if (activeId === id) return;
      if (activeId !== null && pointerPoint && isInSafeZone?.(pointerPoint)) {
        safeTimer = setTimeout(() => commit(id), safeDwellMax);
        return;
      }
      const delay = activeId !== null || performance.now() <= warmUntil ? 0 : openDelay;
      if (delay <= 0) commit(id);
      else openTimer = setTimeout(() => commit(id), delay);
    },
    enterSurface() {
      clearTimeout(closeTimer);
      clearTimeout(safeTimer);
    },
    leaveAll() {
      clearTimeout(openTimer);
      clearTimeout(safeTimer);
      if (activeId === null) return;
      if (closeDelay <= 0) commit(null);
      else closeTimer = setTimeout(() => commit(null), closeDelay);
    },
    dismissNow() {
      warmUntil = 0;
      commit(null);
    },
    destroy: clearAll,
  };
}

/**
 * Adaptive backlog stream pacer for jitter-free AI text rendering at <= 1 commit per animation frame.
 * Keeps rendered output ~`lagSec` behind incoming network bursts and drains within ~`endDrainSec`.
 */
export function createStreamPacer({
  charsPerSec = 110,
  lagSec = 0.4,
  endDrainSec = 0.28,
  unit = "char",
  onText,
  onDone,
} = {}) {
  const seg =
    typeof Intl !== "undefined" && Intl.Segmenter
      ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
      : null;
  const toGraphemes = (str) => (seg ? Array.from(seg.segment(str), (s) => s.segment) : Array.from(str));
  let queue = [];
  let shown = "";
  let rate = charsPerSec;
  let budget = 0;
  let ended = false;
  let raf = 0;
  let lastTs = 0;

  const takeUnits = (maxCount) => {
    if (unit === "phrase") {
      const joined = queue.join("");
      const m = joined.match(/^.*?[,.;:!?\u3002\uff0c\uff1b\uff1a\uff01\uff1f\n]+/s);
      if (m) {
        const consumed = toGraphemes(m[0]).length;
        if (consumed <= Math.max(maxCount * 4, 24) || ended) {
          queue.splice(0, consumed);
          return m[0];
        }
      }
      if (!ended) return "";
    }
    if (unit === "word") {
      const joined = queue.join("");
      const m = joined.match(/^(?:\S+\s*|[\s]+)/);
      if (m) {
        const tok = toGraphemes(m[0]);
        if (tok.length <= Math.max(maxCount * 2, 12) || ended) {
          queue.splice(0, tok.length);
          return m[0];
        }
      }
    }
    return queue.splice(0, Math.max(1, maxCount)).join("");
  };

  const tick = (now) => {
    const dt = lastTs ? Math.min(0.1, (now - lastTs) / 1000) : 1 / 60;
    lastTs = now;
    if (!queue.length) {
      raf = 0;
      if (ended) onDone?.(shown);
      return;
    }
    if (prefersReducedMotion()) {
      shown += queue.splice(0).join("");
      onText?.(shown);
      raf = 0;
      if (ended) onDone?.(shown);
      return;
    }
    const horizon = ended ? Math.max(0.05, endDrainSec) : lagSec;
    const target = Math.max(0.4 * charsPerSec, queue.length / horizon);
    rate += (target - rate) * Math.min(1, dt * 5);
    budget += rate * dt;
    const count = Math.floor(budget);
    if (count >= 1) {
      const chunk = takeUnits(count);
      if (chunk) {
        budget = Math.max(0, budget - toGraphemes(chunk).length);
        shown += chunk;
        onText?.(shown);
      }
    }
    raf = queue.length ? requestAnimationFrame(tick) : 0;
    if (!raf && ended) onDone?.(shown);
  };

  return {
    push(chunk) {
      if (!chunk) return;
      queue.push(...toGraphemes(chunk));
      if (!raf) {
        lastTs = 0;
        raf = requestAnimationFrame(tick);
      }
    },
    finish() {
      ended = true;
      if (!queue.length && !raf) onDone?.(shown);
      else if (!raf) raf = requestAnimationFrame(tick);
    },
    reset() {
      if (raf) cancelAnimationFrame(raf);
      queue = [];
      shown = "";
      rate = charsPerSec;
      budget = 0;
      ended = false;
      raf = 0;
      lastTs = 0;
    },
  };
}

/**
 * Per-unit entrance style calculator for streamed AI text (`blur-in`, `rise`, `soft-edge`,
 * width-matched `decode` stand-ins, and `pixel-trail` block thresholds).
 */
const NARROW_CHARS = new Set(Array.from("ijlftI1!.,;:'\"|()[]-"));
const NARROW_STANDINS = "il1!:;|.";
const WIDE_STANDINS = "acenorsuvxz0235689=+*";

export function streamUnitStyle(
  unitIndex,
  totalShown,
  ageMs,
  { mode = "blur-in", char = "a", stepMs = 55 } = {}
) {
  const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);
  if (prefersReducedMotion()) {
    return { opacity: 1, blurEm: 0, translateYEm: 0, displayChar: char, accentOklch: null, accentMix: 0 };
  }
  const distFromHead = Math.max(0, totalShown - 1 - unitIndex);
  if (mode === "rise") {
    const t = clamp01(ageMs / 500);
    const ease = 1 - (1 - t) ** 3;
    const clearT = clamp01(t / 0.6);
    return {
      opacity: ease,
      blurEm: Number((0.06 * (1 - clearT)).toFixed(4)),
      translateYEm: Number((0.13 * (1 - ease)).toFixed(4)),
      displayChar: char,
      accentOklch: null,
      accentMix: 0,
    };
  }
  if (mode === "soft-edge") {
    const span = 18;
    const u = clamp01(1 - distFromHead / span);
    const hue = Number((300 + 140 * (0.5 - u)).toFixed(1));
    return {
      opacity: Number((0.35 + 0.65 * (1 - u * 0.7)).toFixed(3)),
      blurEm: 0,
      translateYEm: 0,
      displayChar: char,
      accentOklch: u > 0 ? `oklch(0.62 0.21 ${hue})` : null,
      accentMix: Number((u ** 1.25).toFixed(3)),
    };
  }
  if (mode === "decode") {
    const tail = 7;
    if (distFromHead >= tail || /\s/.test(char)) {
      return { opacity: 1, blurEm: 0, translateYEm: 0, displayChar: char, accentOklch: null, accentMix: 0 };
    }
    const tick = Math.floor(ageMs / stepMs);
    const pool = NARROW_CHARS.has(char) ? NARROW_STANDINS : WIDE_STANDINS;
    const hash = Math.abs((unitIndex * 73856093) ^ (tick * 19349663)) % pool.length;
    return {
      opacity: Number((0.68 + 0.32 * (1 - distFromHead / tail)).toFixed(3)),
      blurEm: 0,
      translateYEm: 0,
      displayChar: pool[hash],
      accentOklch: null,
      accentMix: 0,
    };
  }
  if (mode === "pixel-trail") {
    const coarse = distFromHead >= 4 && distFromHead < 12;
    const fine = distFromHead < 4;
    return {
      opacity: 1,
      blurEm: 0,
      translateYEm: 0,
      displayChar: char,
      pixelGridEm: coarse ? 0.19 : fine ? 0.04 : 0,
      alphaThreshold: coarse || fine ? 105 / 255 : 0,
      accentOklch: null,
      accentMix: 0,
    };
  }
  // Default: "blur-in" (400ms total, 0.09em blur clears in first 60%)
  const t = clamp01(ageMs / 400);
  const ease = 1 - (1 - t) ** 3;
  const clearT = clamp01(t / 0.6);
  return {
    opacity: ease,
    blurEm: Number((0.09 * (1 - clearT)).toFixed(4)),
    translateYEm: 0,
    displayChar: char,
    accentOklch: null,
    accentMix: 0,
  };
}

/**
 * Flash-free async wait gate: suppresses fast operations (< `delayMs`) and holds visible
 * loaders for at least `minDwellMs` once shown so spinners never flicker for 1-2 frames.
 */
export function createDelayedLoader({ delayMs = 300, minDwellMs = 500, onChange } = {}) {
  let visible = false;
  let shownAt = 0;
  let delayTimer = 0;
  let hideTimer = 0;
  const clearTimers = () => {
    clearTimeout(delayTimer);
    clearTimeout(hideTimer);
    delayTimer = hideTimer = 0;
  };
  return {
    get visible() {
      return visible;
    },
    begin() {
      clearTimeout(hideTimer);
      hideTimer = 0;
      if (visible || delayTimer) return;
      delayTimer = setTimeout(() => {
        delayTimer = 0;
        visible = true;
        shownAt = performance.now();
        onChange?.(true);
      }, delayMs);
    },
    end() {
      if (delayTimer) {
        clearTimeout(delayTimer);
        delayTimer = 0;
        return;
      }
      if (!visible || hideTimer) return;
      const remain = Math.max(0, minDwellMs - (performance.now() - shownAt));
      if (remain <= 0) {
        visible = false;
        onChange?.(false);
      } else {
        hideTimer = setTimeout(() => {
          hideTimer = 0;
          visible = false;
          onChange?.(false);
        }, remain);
      }
    },
    destroy: clearTimers,
  };
}

/**
 * Spin a refresh/sync action icon smoothly and guarantee landing on an exact integer multiple
 * of 360deg (accelerating over the first 18%, cruising at ~600 deg/s, decelerating over the last 18%).
 */
export async function spinWholeTurns(
  el,
  taskPromise,
  { minTurnMs = 640, cruiseDegPerSec = 600 } = {}
) {
  if (prefersReducedMotion()) return taskPromise;
  const start = performance.now();
  const accelMs = minTurnMs * 0.18;
  let angle = 0;
  let done = false;
  let finishFromAngle = 0;
  let targetAngle = 360;
  let decelStart = 0;
  let decelDuration = minTurnMs * 0.18;
  let last = start;

  let result;
  let error;
  let failed = false;
  Promise.resolve(taskPromise).then(
    (v) => {
      result = v;
      done = true;
    },
    (err) => {
      error = err;
      failed = true;
      done = true;
    }
  );

  await new Promise((resolve) => {
    const step = (now) => {
      const dt = Math.min(0.064, (now - last) / 1000);
      last = now;
      const elapsed = now - start;
      if (!decelStart) {
        const ramp = Math.min(1, elapsed / Math.max(1, accelMs));
        const speed = cruiseDegPerSec * (ramp * ramp * (3 - 2 * ramp));
        angle += speed * dt;
        if (done && elapsed >= minTurnMs * 0.82) {
          finishFromAngle = angle;
          const turns = Math.max(1, Math.ceil((angle + cruiseDegPerSec * 0.09) / 360));
          targetAngle = turns * 360;
          const remDeg = Math.max(36, targetAngle - finishFromAngle);
          decelDuration = Math.max(minTurnMs * 0.18, (2 * remDeg) / cruiseDegPerSec * 1000);
          decelStart = now;
        }
      } else {
        const u = Math.min(1, (now - decelStart) / decelDuration);
        const easeOut = 1 - (1 - u) ** 3;
        angle = finishFromAngle + (targetAngle - finishFromAngle) * easeOut;
        if (u >= 1) {
          el.style.transform = "";
          resolve();
          return;
        }
      }
      el.style.transform = `rotate(${angle.toFixed(2)}deg)`;
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
  if (failed) throw error;
  return result;
}

/**
 * Neighboring drag-reorder ripple displacement (`+/- A * 0.7^n` with `24ms * n` stagger)
 * when the dragged item's ghost crosses into `dropGapIndex`.
 */
export function computeReorderRipple(
  itemIndex,
  dropGapIndex,
  { amplitudePx = 8, decay = 0.7, stepDelayMs = 24, settleMs = 250 } = {}
) {
  if (prefersReducedMotion()) return { offsetPx: 0, delayMs: 0, settleMs: 0 };
  const before = itemIndex < dropGapIndex;
  const n = before ? dropGapIndex - 1 - itemIndex : itemIndex - dropGapIndex;
  const dir = before ? -1 : 1;
  return {
    distanceSteps: n,
    offsetPx: Number((dir * amplitudePx * decay ** n).toFixed(2)),
    delayMs: n * stepDelayMs,
    settleMs,
  };
}

/**
 * Split a locale-formatted number into static affixes (`currency`, `percentSign`, `unit`)
 * and right-aligned animated digit columns via `Intl.NumberFormat().formatToParts()`.
 */
const STATIC_AFFIX_TYPES = new Set(["currency", "percentSign", "unit"]);

export function splitFormattedNumber(value, locale = undefined, formatOptions = {}) {
  const fmt = new Intl.NumberFormat(locale, formatOptions);
  const parts = fmt.formatToParts(value);
  let firstNum = -1;
  let lastNum = -1;
  parts.forEach((p, i) => {
    if (!STATIC_AFFIX_TYPES.has(p.type) && p.type !== "literal") {
      if (firstNum === -1) firstNum = i;
      lastNum = i;
    }
  });
  if (firstNum === -1) return { prefix: fmt.format(value), bodyParts: [], suffix: "" };
  const prefix = parts
    .slice(0, firstNum)
    .map((p) => p.value)
    .join("");
  const suffix = parts
    .slice(lastNum + 1)
    .map((p) => p.value)
    .join("");
  const body = parts
    .slice(firstNum, lastNum + 1)
    .map((p) => p.value)
    .join("");
  return { prefix, body, suffix, parts };
}

/**
 * Evaluate all 6 locale-aware number transition modes (`odometer`, `count-up`, `slide`, `pop`,
 * `blur-morph`, `flip`) at normalized `progress` [0, 1].
 */
export function evaluateNumberTransition(
  fromValue,
  toValue,
  progress,
  { locale = undefined, formatOptions = {}, mode = "odometer" } = {}
) {
  const t = Math.min(1, Math.max(0, progress));
  const rm = prefersReducedMotion();
  const a = splitFormattedNumber(fromValue, locale, formatOptions);
  const b = splitFormattedNumber(toValue, locale, formatOptions);
  const dir = toValue >= fromValue ? 1 : -1;
  if (rm) {
    return { mode, durationMs: 0, prefix: b.prefix, suffix: b.suffix, displayBody: b.body, columns: [] };
  }
  if (mode === "count-up") {
    const ease = t >= 1 ? 1 : 1 - 2 ** (-10 * t);
    const cur = fromValue + (toValue - fromValue) * ease;
    const mid = splitFormattedNumber(cur, locale, formatOptions);
    return { mode, durationMs: 1200, prefix: mid.prefix, suffix: mid.suffix, displayBody: mid.body };
  }
  if (mode === "slide") {
    const ease = 1 - (1 - t) ** 3;
    return {
      mode,
      durationMs: 380,
      prefix: b.prefix,
      suffix: b.suffix,
      outgoing: { text: a.body, yPct: -dir * 70 * ease, opacity: 1 - ease, blurPx: 2 * Math.sin(Math.PI * t) },
      incoming: { text: b.body, yPct: dir * 70 * (1 - ease), opacity: ease, blurPx: 2 * Math.sin(Math.PI * t) },
    };
  }
  if (mode === "pop") {
    const scale =
      t < 0.3
        ? 1 + 0.3 * (t / 0.3)
        : 1 + 0.3 * Math.exp(-6 * ((t - 0.3) / 0.7)) * Math.cos(9 * ((t - 0.3) / 0.7));
    return {
      mode,
      durationMs: 420,
      prefix: b.prefix,
      suffix: b.suffix,
      displayBody: t < 0.15 ? a.body : b.body,
      scale: Number(scale.toFixed(4)),
      ringScale: Number((1 + 1.1 * (1 - (1 - t) ** 2)).toFixed(3)),
      ringOpacity: Number(((1 - t) ** 1.6 * 0.45).toFixed(3)),
    };
  }
  if (mode === "blur-morph") {
    const outT = Math.min(1, t / 0.55);
    const inT = Math.min(1, Math.max(0, (t - 0.18) / 0.82));
    return {
      mode,
      durationMs: 460,
      prefix: b.prefix,
      suffix: b.suffix,
      outgoing: { text: a.body, opacity: 1 - outT, blurPx: 6 * outT, scale: 1 - 0.06 * outT },
      incoming: { text: b.body, opacity: inT, blurPx: 6 * (1 - inT), scale: 1.06 - 0.06 * inT },
    };
  }
  if (mode === "flip") {
    const topFoldDeg = t < 0.5 ? -90 * (t / 0.5) : -90;
    const bottomUnfoldDeg = t < 0.5 ? 90 : 90 * (1 - (t - 0.5) / 0.5);
    return {
      mode,
      durationMs: 560,
      perspectivePx: 300,
      prefix: b.prefix,
      suffix: b.suffix,
      oldText: a.body,
      newText: b.body,
      topFlapRotateXDeg: Number(topFoldDeg.toFixed(2)),
      bottomFlapRotateXDeg: Number(bottomUnfoldDeg.toFixed(2)),
    };
  }
  // Default: "odometer" (700ms back-out c=0.66, 45ms right-to-left place stagger, 18% mask fade)
  const durationMs = 700;
  const staggerMs = 45;
  const c = 0.66;
  const backOut = (u) => 1 + (c + 1) * (u - 1) ** 3 + c * (u - 1) ** 2;
  const aChars = Array.from(a.body);
  const bChars = Array.from(b.body);
  const maxLen = Math.max(aChars.length, bChars.length);
  const columns = [];
  let placeFromRight = 0;
  for (let idx = maxLen - 1; idx >= 0; idx--) {
    const chA = aChars[idx - (maxLen - aChars.length)] ?? "";
    const chB = bChars[idx - (maxLen - bChars.length)] ?? "";
    const isDigit = /^\d$/.test(chB);
    const delayFrac = isDigit ? Math.min(0.45, (placeFromRight * staggerMs) / durationMs) : 0;
    if (isDigit) placeFromRight++;
    const localU = Math.min(1, Math.max(0, (t - delayFrac) / (1 - delayFrac || 1)));
    const eased = chA === chB ? 1 : backOut(localU);
    const dA = /^\d$/.test(chA) ? Number(chA) : 0;
    const dB = isDigit ? Number(chB) : 0;
    let steps = dB - dA;
    if (dir > 0 && steps < 0) steps += 10;
    if (dir < 0 && steps > 0) steps -= 10;
    columns.unshift({
      fromChar: chA,
      toChar: chB,
      isDigit,
      wheelSteps: isDigit && chA !== chB ? Number((steps * eased).toFixed(4)) : 0,
      opacity: chA === "" ? localU : chB === "" ? 1 - localU : 1,
    });
  }
  return {
    mode: "odometer",
    durationMs,
    maskCss: "linear-gradient(to bottom, transparent 0%, #000 18%, #000 82%, transparent 100%)",
    prefix: b.prefix,
    suffix: b.suffix,
    columns,
  };
}

/**
 * Detect whether the OS/browser reserves classic layout-consuming scrollbars (`offsetWidth - clientWidth > 0`)
 * and compute smooth thin-overlay scrollbar thumb geometry (`[32px, 40% track]`).
 */
export function probeClassicScrollbars(doc = globalThis.document) {
  if (!doc?.body) return false;
  const probe = doc.createElement("div");
  probe.style.cssText =
    "position:fixed;top:-9999px;width:60px;height:60px;overflow:scroll;visibility:hidden;pointer-events:none";
  doc.body.appendChild(probe);
  const classicWidth = probe.offsetWidth - probe.clientWidth;
  probe.remove();
  return classicWidth > 0;
}

export function computeOverlayThumb({
  scrollTop = 0,
  scrollHeight = 1,
  clientHeight = 1,
  trackLength = 100,
  prevThumbSize = 0,
  contentChanged = false,
  dtSec = 1 / 60,
} = {}) {
  const scrollable = Math.max(0, scrollHeight - clientHeight);
  if (scrollable <= 0.5) return { visible: false, thumbSize: 0, thumbOffset: 0 };
  const viewShare = clientHeight / Math.max(scrollHeight, 1);
  const targetSize = Math.min(trackLength * 0.4, Math.max(32, trackLength * viewShare));
  const thumbSize =
    contentChanged && prevThumbSize > 0 && !prefersReducedMotion()
      ? prevThumbSize + (targetSize - prevThumbSize) * (1 - Math.exp(-14 * dtSec))
      : targetSize;
  const travel = Math.max(0, trackLength - thumbSize);
  const ratio = Math.min(1, Math.max(0, scrollTop / scrollable));
  return {
    visible: true,
    thumbSize: Number(thumbSize.toFixed(2)),
    thumbOffset: Number((ratio * travel).toFixed(2)),
  };
}
