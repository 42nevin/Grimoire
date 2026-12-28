// Zero-dependency opt-in procedural UI visual effects:
// 1. 5-state arc-length-resampled parametric AI agent loader (`createAgentLoader`)
// 2. Superellipse SVG path, thick-rim liquid-glass displacement filter & inline empty-state wireframe (`superellipsePath`, `buildLiquidGlassFilter`, `sampleBackdropStats`, `buildEmptyStateWireframeSvg`)
// 3. Parametric ASCII & Bayer 4x4 ordered-dither media renderer & dot-matrix image wait patterns (`renderAsciiDither`, `computeDotMatrixPattern`)
// 4. 3D holographic tilt/flip & book-fan card pose controllers (`bindHoloCard`, `computeBookFanLayers`)
// 5. Scroll-driven 100svh card progressions & cylindrical 3D ring poses (`scrollCardTransforms`, `computeRingCardPose`)
// 6. WebGL2 fragment shader runner & shader sources (`mountFragmentCanvas`, `GLSL_SHADERS`: bento wave light,
//    shockwave chromatic halo, glass-refracted image reveal, and card-delete burn/plume) +
//    arc-length cylinder sticker-peel & rigid-block shatter helpers (`computeStickerPeelVertex`, `stepBlockShatter`).
//
// Apply visual effects ONLY when requested or on a designated focal surface; every helper honors
// prefers-reduced-motion and pauses its rAF/GPU loop completely when idle or off-screen.

const reducedMotion = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const smoothstep = (e0, e1, x) => {
  const t = clamp((x - e0) / (e1 - e0 || 1), 0, 1);
  return t * t * (3 - 2 * t);
};
const mix = (a, b, t) => a + (b - a) * t;

/* ============================================================================
 * 1. Five-State Parametric AI Agent Loader (Arc-Length Resampled 64x64 Canvas)
 * States: "thinking" | "working" | "waiting" | "done" | "error"
 * ========================================================================== */

const AGENT_STATE_PARAMS = {
  thinking: { speed: 60, spin: 0, trail: 0.28, guide: 1.0, slot: 0 },
  working: { speed: 96, spin: 0.9, trail: 0.22, guide: 1.0, slot: 1 },
  waiting: { speed: 26, spin: 0, trail: 0.42, guide: 0.6, slot: 2 },
  done: { speed: 0, spin: 0, trail: 0.28, guide: 0, slot: 0 },
  error: { speed: 0, spin: 0, trail: 0.28, guide: 0, slot: 0 },
};

const CURVE_FAMILIES = {
  rose: [3, 5, 2].map((k) => (u) => {
    const th = u * Math.PI * (k % 2 === 0 ? 2 : 1) * 2;
    const r = 26 * Math.cos(k * th);
    return [32 + r * Math.cos(th), 32 + r * Math.sin(th)];
  }),
  circle: [23, 23, 23].map((rad) => (u) => {
    const th = u * Math.PI * 2;
    return [32 + rad * Math.cos(th), 32 + rad * Math.sin(th)];
  }),
  lemniscate: [0, 1, 2].map((idx) => (u) => {
    const th = u * Math.PI * 2;
    if (idx === 2) return [32 + 23 * Math.cos(th), 32 + 23 * Math.sin(th)];
    const d = 1 + Math.sin(th) ** 2;
    return [32 + (25.5 * Math.cos(th)) / d, 32 + (25.5 * Math.sin(th) * Math.cos(th)) / d];
  }),
  spirograph: [
    [5, 3, 5],
    [7, 4, 6],
    [3, 1, 1.2],
  ].map(([R, r, d]) => (u) => {
    const th = u * Math.PI * 2 * r;
    const diff = R - r;
    const x = diff * Math.cos(th) + d * Math.cos((diff / r) * th);
    const y = diff * Math.sin(th) - d * Math.sin((diff / r) * th);
    const scale = 25 / (Math.abs(diff) + d);
    return [32 + x * scale, 32 + y * scale];
  }),
  knot: [2, 3, 0].map((p) => (u) => {
    const t = u * Math.PI * 2;
    if (p === 0) return [32 + 23 * Math.cos(t), 32 + 23 * Math.sin(t)];
    const s = p === 2 ? 8.6 : 8.4;
    return [32 + s * (Math.sin(t) + 2 * Math.sin(p * t)), 32 + s * (Math.cos(t) - 2 * Math.cos(p * t))];
  }),
  superellipse: [
    [4, 22],
    [2 / 3, 26],
    [2, 23],
  ].map(([n, rad]) => (u) => {
    const th = u * Math.PI * 2;
    const c = Math.cos(th);
    const s = Math.sin(th);
    const p = 2 / n;
    return [
      32 + rad * Math.sign(c) * Math.abs(c) ** p,
      32 + rad * Math.sign(s) * Math.abs(s) ** p,
    ];
  }),
  ripple: [
    [6, 4],
    [9, 4.5],
    [3, 3],
  ].map(([n, a]) => (u) => {
    const th = u * Math.PI * 2;
    const r = 22 + a * Math.sin(n * th);
    return [32 + r * Math.cos(th), 32 + r * Math.sin(th)];
  }),
};

export function resampleClosedCurveByArcLength(fn, samples = 240, dense = 960) {
  const raw = [];
  const cum = [0];
  for (let i = 0; i <= dense; i++) {
    raw.push(fn(i / dense));
    if (i > 0) {
      const dx = raw[i][0] - raw[i - 1][0];
      const dy = raw[i][1] - raw[i - 1][1];
      cum.push(cum[i - 1] + Math.hypot(dx, dy));
    }
  }
  const total = cum[dense] || 1;
  const out = [];
  let j = 0;
  for (let k = 0; k < samples; k++) {
    const target = (k / samples) * total;
    while (j < dense - 1 && cum[j + 1] < target) j++;
    const span = cum[j + 1] - cum[j] || 1;
    const t = (target - cum[j]) / span;
    out.push([mix(raw[j][0], raw[j + 1][0], t), mix(raw[j][1], raw[j + 1][1], t)]);
  }
  return { points: out, length: total };
}

const mixRgbCss = (bg, fg, weight) =>
  `rgb(${Math.round(mix(bg[0], fg[0], weight))} ${Math.round(mix(bg[1], fg[1], weight))} ${Math.round(mix(bg[2], fg[2], weight))})`;

function strokePartialPolyline(ctx, pts, progress) {
  if (progress <= 0) return;
  let total = 0;
  const segs = [];
  for (let i = 1; i < pts.length; i++) {
    const len = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    segs.push(len);
    total += len;
  }
  let budget = total * clamp(progress, 0, 1);
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 0; i < segs.length && budget > 0; i++) {
    const k = Math.min(1, budget / (segs[i] || 1));
    ctx.lineTo(mix(pts[i][0], pts[i + 1][0], k), mix(pts[i][1], pts[i + 1][1], k));
    budget -= segs[i];
  }
  ctx.stroke();
}

export function createAgentLoader(
  canvas,
  {
    family = "rose",
    state = "thinking",
    inkRgb = [20, 20, 20],
    errorRgb = [220, 38, 38],
    surfaceRgb = [255, 255, 255],
    samples = 240,
  } = {}
) {
  const ctx = canvas.getContext("2d");
  const curves = (CURVE_FAMILIES[family] || CURVE_FAMILIES.rose).map((fn) =>
    resampleClosedCurveByArcLength(fn, samples)
  );
  let curState = state;
  let fromPts = curves[AGENT_STATE_PARAMS[state]?.slot ?? 0].points;
  let toPts = fromPts;
  let curLen = curves[AGENT_STATE_PARAMS[state]?.slot ?? 0].length;
  let morphStart = 0;
  let terminalStart = state === "done" || state === "error" ? performance.now() : 0;
  let speed = AGENT_STATE_PARAMS[state]?.speed ?? 60;
  let spin = AGENT_STATE_PARAMS[state]?.spin ?? 0;
  let trail = AGENT_STATE_PARAMS[state]?.trail ?? 0.28;
  let guide = AGENT_STATE_PARAMS[state]?.guide ?? 1;
  let head = 0;
  let angle = 0;
  let raf = 0;
  let lastTs = 0;

  const drawFrame = (now) => {
    const dpr = Math.max(2, Math.min(3, globalThis.devicePixelRatio || 2));
    const cssSize = canvas.clientWidth || 24;
    const px = Math.round(cssSize * dpr);
    if (canvas.width !== px || canvas.height !== px) {
      canvas.width = canvas.height = px;
    }
    const dt = lastTs ? Math.min(0.064, (now - lastTs) / 1000) : 1 / 60;
    lastTs = now;
    const target = AGENT_STATE_PARAMS[curState] || AGENT_STATE_PARAMS.thinking;
    const rate = curState === "error" ? 16 : curState === "done" ? 4 : 7;
    const alpha = Math.min(1, dt * rate);
    speed = mix(speed, target.speed, alpha);
    spin = mix(spin, target.spin, alpha);
    trail = mix(trail, target.trail, alpha);
    guide = mix(guide, target.guide, alpha);
    if (!reducedMotion()) {
      head = (head + (speed * dt) / (curLen || 140)) % 1;
      angle += spin * dt;
    }

    const morphT = morphStart ? clamp((now - morphStart) / 520, 0, 1) : 1;
    const morphE = reducedMotion() ? 1 : 1 - (1 - morphT) ** 3;
    ctx.save();
    ctx.setTransform(px / 64, 0, 0, px / 64, 0, 0);
    ctx.clearRect(0, 0, 64, 64);

    if (guide > 0.01) {
      ctx.save();
      ctx.translate(32, 32);
      ctx.rotate(angle);
      ctx.translate(-32, -32);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = mixRgbCss(surfaceRgb, inkRgb, 0.16 * guide);
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      for (let i = 0; i < samples; i++) {
        const x = mix(fromPts[i][0], toPts[i][0], morphE);
        const y = mix(fromPts[i][1], toPts[i][1], morphE);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.stroke();

      const segCount = Math.max(6, Math.round(samples * trail));
      const headIdx = reducedMotion() ? 0 : head * samples;
      for (let s = 1; s <= segCount; s++) {
        const u = s / segCount;
        const i0 = ((Math.floor(headIdx - segCount + s - 1) % samples) + samples) % samples;
        const i1 = (i0 + 1) % samples;
        const tone = (0.16 + 0.84 * u ** 1.6) * guide;
        ctx.strokeStyle = mixRgbCss(surfaceRgb, inkRgb, tone);
        ctx.lineWidth = 2.8 + 2.4 * u ** 1.1;
        ctx.beginPath();
        ctx.moveTo(mix(fromPts[i0][0], toPts[i0][0], morphE), mix(fromPts[i0][1], toPts[i0][1], morphE));
        ctx.lineTo(mix(fromPts[i1][0], toPts[i1][0], morphE), mix(fromPts[i1][1], toPts[i1][1], morphE));
        ctx.stroke();
      }
      ctx.restore();
    }

    let settled = false;
    if (curState === "done" || curState === "error") {
      const elapsed = now - terminalStart;
      const writeT = reducedMotion() ? 1 : clamp((elapsed - 140) / 420, 0, 1);
      const writeE = 1 - (1 - writeT) ** 3;
      const shakeT = Math.max(0, (elapsed - 560) / 1000);
      const shakeX =
        curState === "error" && !reducedMotion() && shakeT < 0.7
          ? 1.6 * Math.sin(2 * Math.PI * 7 * shakeT) * Math.exp(-7 * shakeT)
          : 0;
      ctx.save();
      ctx.translate(shakeX, 0);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.lineWidth = 4.8;
      ctx.strokeStyle = mixRgbCss(surfaceRgb, curState === "error" ? errorRgb : inkRgb, 1);
      if (curState === "done") {
        strokePartialPolyline(
          ctx,
          [
            [17, 33],
            [27, 43],
            [47, 22],
          ],
          writeE
        );
      } else {
        strokePartialPolyline(
          ctx,
          [
            [21, 21],
            [43, 43],
          ],
          clamp(writeE * 2, 0, 1)
        );
        strokePartialPolyline(
          ctx,
          [
            [43, 21],
            [21, 43],
          ],
          clamp(writeE * 2 - 1, 0, 1)
        );
      }
      ctx.restore();
      settled = guide < 0.015 && writeT >= 1 && (curState === "done" || shakeT >= 0.7 || reducedMotion());
    } else if (reducedMotion()) {
      settled = morphT >= 1;
    }

    ctx.restore();
    raf = settled ? 0 : requestAnimationFrame(drawFrame);
  };

  const start = () => {
    if (!raf) {
      lastTs = 0;
      raf = requestAnimationFrame(drawFrame);
    }
  };
  start();

  return {
    setState(nextState) {
      if (nextState === curState) return;
      const now = performance.now();
      const morphT = morphStart ? clamp((now - morphStart) / 520, 0, 1) : 1;
      const morphE = 1 - (1 - morphT) ** 3;
      fromPts = fromPts.map((p, i) => [mix(p[0], toPts[i][0], morphE), mix(p[1], toPts[i][1], morphE)]);
      const nextCfg = AGENT_STATE_PARAMS[nextState] || AGENT_STATE_PARAMS.thinking;
      toPts = curves[nextCfg.slot].points;
      curLen = curves[nextCfg.slot].length;
      curState = nextState;
      morphStart = now;
      if (nextState === "done" || nextState === "error") terminalStart = now;
      start();
    },
    destroy() {
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    },
  };
}

/* ============================================================================
 * 2. Superellipse SVG Path, Liquid-Glass Refraction Filter & Empty-State Wireframes
 * ========================================================================== */

export function superellipsePath(width, height, radius, exponentK = 1.25, stepsPerCorner = 16) {
  const r = Math.min(radius, width / 2, height / 2);
  if (r <= 0) return `M0,0 H${width} V${height} H0 Z`;
  const n = 2 ** exponentK;
  const p = 2 / n;
  const corner = (cx, cy, a0, a1) => {
    const pts = [];
    for (let i = 0; i <= stepsPerCorner; i++) {
      const a = mix(a0, a1, i / stepsPerCorner);
      const c = Math.cos(a);
      const s = Math.sin(a);
      const x = cx + r * Math.sign(c) * Math.abs(c) ** p;
      const y = cy + r * Math.sign(s) * Math.abs(s) ** p;
      pts.push(`${x.toFixed(2)},${y.toFixed(2)}`);
    }
    return pts;
  };
  const tr = corner(width - r, r, -Math.PI / 2, 0);
  const br = corner(width - r, height - r, 0, Math.PI / 2);
  const bl = corner(r, height - r, Math.PI / 2, Math.PI);
  const tl = corner(r, r, Math.PI, (3 * Math.PI) / 2);
  return `M${r.toFixed(2)},0 L${tr.join(" L")} L${br.join(" L")} L${bl.join(" L")} L${tl.join(" L")} Z`;
}

export function buildLiquidGlassFilter({
  id = "liquid-glass-lens",
  width = 320,
  height = 180,
  radius = 24,
  rimWidth = Math.max(4, Math.min(44, Math.min(width, height) / 3.5)),
  dispersion = 0.15,
  superellipseK = 1.25,
} = {}) {
  if (
    typeof CSS !== "undefined" &&
    (!CSS.supports?.("backdrop-filter", "url(#a)") || /Firefox\//i.test(navigator?.userAgent || ""))
  ) {
    return null;
  }
  const w = Math.max(32, Math.round(width));
  const h = Math.max(32, Math.round(height));
  const r = Math.min(radius, w / 2, h / 2);
  const n = 2 ** superellipseK;
  const maxOffset = 1.1 * rimWidth;
  const cnv = document.createElement("canvas");
  cnv.width = w;
  cnv.height = h;
  const ctx = cnv.getContext("2d");
  const img = ctx.createImageData(w, h);
  const data = img.data;

  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const px = x - w / 2;
      const py = y - h / 2;
      const qx = Math.abs(px) - (w / 2 - r);
      const qy = Math.abs(py) - (h / 2 - r);
      const mx = Math.max(qx, 0);
      const my = Math.max(qy, 0);
      const sdf = (mx ** n + my ** n) ** (1 / n) + Math.min(Math.max(qx, qy), 0) - r;
      const d = Math.max(0, -sdf);
      let ox = 0;
      let oy = 0;
      if (d > 0 && d < rimWidth) {
        const eps = 0.5;
        const gx = px >= 0 ? (mx > 0 ? mx ** (n - 1) : qx > qy ? 1 : 0) : -(mx > 0 ? mx ** (n - 1) : qx > qy ? 1 : 0);
        const gy = py >= 0 ? (my > 0 ? my ** (n - 1) : qy >= qx ? 1 : 0) : -(my > 0 ? my ** (n - 1) : qy >= qx ? 1 : 0);
        const gl = Math.hypot(gx, gy) || eps;
        const mag = maxOffset * (1 - d / rimWidth) ** 2.6;
        ox = (-gx / gl) * mag;
        oy = (-gy / gl) * mag;
      }
      const idx = (y * w + x) * 4;
      data[idx] = clamp(Math.round(128 + (ox / (maxOffset || 1)) * 127), 0, 255);
      data[idx + 1] = clamp(Math.round(128 + (oy / (maxOffset || 1)) * 127), 0, 255);
      data[idx + 2] = 128;
      data[idx + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  const dataUrl = cnv.toDataURL("image/png");
  const sBase = (2 * maxOffset).toFixed(2);
  const sRed = (2 * maxOffset * (1 + dispersion)).toFixed(2);
  const sBlue = (2 * maxOffset * (1 - dispersion)).toFixed(2);
  const svgMarkup = `<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" style="position:absolute">
    <filter id="${id}" x="0%" y="0%" width="100%" height="100%" color-interpolation-filters="sRGB">
      <feImage href="${dataUrl}" x="0" y="0" width="${w}" height="${h}" result="map" preserveAspectRatio="none"/>
      <feDisplacementMap in="SourceGraphic" in2="map" scale="${sRed}" xChannelSelector="R" yChannelSelector="G" result="dispR"/>
      <feDisplacementMap in="SourceGraphic" in2="map" scale="${sBase}" xChannelSelector="R" yChannelSelector="G" result="dispG"/>
      <feDisplacementMap in="SourceGraphic" in2="map" scale="${sBlue}" xChannelSelector="R" yChannelSelector="G" result="dispB"/>
      <feColorMatrix in="dispR" type="matrix" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0" result="chR"/>
      <feColorMatrix in="dispG" type="matrix" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="chG"/>
      <feColorMatrix in="dispB" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0" result="chB"/>
      <feBlend in="chR" in2="chG" mode="screen" result="rg"/>
      <feBlend in="rg" in2="chB" mode="screen"/>
    </filter>
  </svg>`;
  return { id, cssFilterUrl: `url(#${id})`, svgMarkup, mapDataUrl: dataUrl };
}

export function sampleBackdropStats(imageData, { prevDarkInk = true } = {}) {
  const { data, width, height } = imageData;
  const lumas = [];
  const chromas = [];
  for (let gy = 0; gy < 3; gy++) {
    for (let gx = 0; gx < 5; gx++) {
      const x = Math.min(width - 1, Math.round(((gx + 0.5) / 5) * width));
      const y = Math.min(height - 1, Math.round(((gy + 0.5) / 3) * height));
      const i = (y * width + x) * 4;
      const r = data[i] / 255;
      const g = data[i + 1] / 255;
      const b = data[i + 2] / 255;
      lumas.push(0.299 * r + 0.587 * g + 0.114 * b);
      chromas.push(Math.max(r, g, b) - Math.min(r, g, b));
    }
  }
  lumas.sort((a, b) => a - b);
  const trimmed = lumas.slice(2, -2);
  const luma = trimmed.reduce((a, b) => a + b, 0) / trimmed.length;
  const texture = lumas[lumas.length - 1] - lumas[0];
  const chroma = chromas.reduce((a, b) => a + b, 0) / chromas.length;
  const darkInk = prevDarkInk ? luma >= 0.45 : luma > 0.55;
  const inkLuma = darkInk ? 0.08 : 0.94;
  const density = clamp(0.55 * (1 - Math.abs(luma - inkLuma)) + 0.7 * texture + 0.3 * chroma, 0, 1);
  const saturationKeep = Math.max(0.45, 1 - 0.75 * chroma);
  return { luma, texture, chroma, darkInk, density, saturationKeep };
}

export function buildEmptyStateWireframeSvg({
  variant = "page",
  surfaceColor = "var(--surface-elevated, #ffffff)",
  borderColor = "var(--border-subtle, #e2e8f0)",
  inkColor = "var(--ink-primary, #0f172a)",
  accentColor = null,
} = {}) {
  if (variant === "no-results") {
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 60" width="80" height="60" aria-hidden="true" fill="none">
      <rect x="14" y="12" width="52" height="15" rx="6" fill="${surfaceColor}" stroke="${borderColor}" stroke-width="1"/>
      <circle cx="22" cy="19.5" r="3.2" stroke="${inkColor}" stroke-opacity="0.45" stroke-width="1.2"/>
      <rect x="29" y="17.5" width="26" height="4" rx="2" fill="${inkColor}" fill-opacity="0.28"/>
      <rect x="18" y="33" width="44" height="15" rx="6" fill="${surfaceColor}" stroke="${borderColor}" stroke-width="1" opacity="0.72"/>
      <rect x="24" y="38.5" width="22" height="4" rx="2" fill="${inkColor}" fill-opacity="0.14"/>
    </svg>`;
  }
  const ctaDot = accentColor
    ? `<circle cx="91" cy="29" r="3.5" fill="${accentColor}" fill-opacity="0.72"/>`
    : `<rect x="85" y="26.5" width="11" height="5" rx="2.5" fill="${inkColor}" fill-opacity="0.28"/>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 90" width="120" height="90" aria-hidden="true" fill="none">
    <rect x="20" y="48" width="80" height="28" rx="10" fill="${surfaceColor}" stroke="${borderColor}" stroke-width="1" opacity="0.62"/>
    <rect x="30" y="57" width="34" height="4" rx="2" fill="${inkColor}" fill-opacity="0.14"/>
    <rect x="30" y="65" width="52" height="4" rx="2" fill="${inkColor}" fill-opacity="0.14"/>
    <rect x="14" y="14" width="92" height="42" rx="10" fill="${surfaceColor}" stroke="${borderColor}" stroke-width="1"/>
    <rect x="24" y="24" width="12" height="12" rx="4" fill="${inkColor}" fill-opacity="0.14"/>
    <rect x="42" y="24.5" width="34" height="5" rx="2.5" fill="${inkColor}" fill-opacity="0.52"/>
    <rect x="42" y="33" width="24" height="4" rx="2" fill="${inkColor}" fill-opacity="0.28"/>
    ${ctaDot}
    <rect x="24" y="44" width="72" height="4" rx="2" fill="${inkColor}" fill-opacity="0.14"/>
  </svg>`;
}

/* ============================================================================
 * 3. Parametric ASCII & Bayer 4x4 Ordered-Dither Renderer + Dot-Matrix Wait
 * ========================================================================== */

const ASCII_RAMP = "  .,:;-=+xX08S#&@";
const BAYER_4X4 = [
  [0, 8, 2, 10],
  [12, 4, 14, 6],
  [3, 11, 1, 9],
  [15, 7, 13, 5],
];

export function renderAsciiDither(
  sourceCanvasOrImg,
  targetCanvas,
  {
    mode = "dither",
    strength = 100,
    size = mode === "ascii" ? 37 : 15,
    spacing = 0,
    darkInk = true,
  } = {}
) {
  const s = clamp(strength / 100, 0, 1);
  const w = targetCanvas.clientWidth || targetCanvas.width || 480;
  const h = targetCanvas.clientHeight || targetCanvas.height || 320;
  const dpr = Math.min(1.6, globalThis.devicePixelRatio || 1);
  targetCanvas.width = Math.min(2048, Math.round(w * dpr));
  targetCanvas.height = Math.min(2048, Math.round(h * dpr));
  const ctx = targetCanvas.getContext("2d");

  const sampleW = Math.min(480, Math.max(64, Math.round(w)));
  const sampleH = Math.max(64, Math.round((sampleW * h) / (w || 1)));
  const off = document.createElement("canvas");
  off.width = sampleW;
  off.height = sampleH;
  const octx = off.getContext("2d", { willReadFrequently: true });
  octx.fillStyle = "#ffffff";
  octx.fillRect(0, 0, sampleW, sampleH);
  octx.drawImage(sourceCanvasOrImg, 0, 0, sampleW, sampleH);
  const src = octx.getImageData(0, 0, sampleW, sampleH).data;

  if (mode === "dither") {
    const maxPx = w < 720 ? 7 : 9;
    const pxSize = Math.max(2, Math.round(mix(2, maxPx, size / 100)));
    const patScale = Math.max(1, Math.round(mix(1, 4, spacing / 100)));
    const levels = Math.max(2, Math.round(mix(8, 2, s)));
    const blend = mix(0.32, 1, s);
    const bw = Math.max(1, Math.floor(w / pxSize));
    const bh = Math.max(1, Math.floor(h / pxSize));
    const small = document.createElement("canvas");
    small.width = bw;
    small.height = bh;
    const sctx = small.getContext("2d");
    const out = sctx.createImageData(bw, bh);
    for (let y = 0; y < bh; y++) {
      for (let x = 0; x < bw; x++) {
        const sx = Math.min(sampleW - 1, Math.floor(((x + 0.5) / bw) * sampleW));
        const sy = Math.min(sampleH - 1, Math.floor(((y + 0.5) / bh) * sampleH));
        const si = (sy * sampleW + sx) * 4;
        const r = src[si];
        const g = src[si + 1];
        const b = src[si + 2];
        const luma = 0.299 * r + 0.587 * g + 0.114 * b;
        const satBoost = 1.06 + 0.18 * s;
        const thr = (BAYER_4X4[Math.floor(y / patScale) % 4][Math.floor(x / patScale) % 4] + 0.5) / 16;
        const di = (y * bw + x) * 4;
        for (let c = 0; c < 3; c++) {
          const ch = clamp(luma + (src[si + c] - luma) * satBoost, 0, 255);
          const sc = (ch / 255) * (levels - 1);
          const q = Math.floor(sc) + (sc - Math.floor(sc) > thr ? 1 : 0);
          out.data[di + c] = Math.round(ch + ((q / (levels - 1)) * 255 - ch) * blend);
        }
        out.data[di + 3] = 255;
      }
    }
    sctx.putImageData(out, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(small, 0, 0, targetCanvas.width, targetCanvas.height);
    return;
  }

  // ASCII mode with 8th/92nd percentile normalization
  const lumas = [];
  const stride = Math.max(1, Math.floor((sampleW * sampleH) / 12000));
  for (let i = 0; i < sampleW * sampleH; i += stride) {
    const k = i * 4;
    lumas.push((0.299 * src[k] + 0.587 * src[k + 1] + 0.114 * src[k + 2]) / 255);
  }
  lumas.sort((a, b) => a - b);
  const low = lumas[Math.floor(lumas.length * 0.08)] ?? 0;
  const high = lumas[Math.floor(lumas.length * 0.92)] ?? 1;

  ctx.save();
  ctx.scale(targetCanvas.width / w, targetCanvas.height / h);
  ctx.clearRect(0, 0, w, h);
  const maxFont = w < 720 ? 22 : 24;
  const fontPx = Math.round(mix(7, maxFont, size / 100));
  ctx.font = `${fontPx}px ui-monospace, SFMono-Regular, Menlo, monospace`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const glyphW = ctx.measureText("@").width || fontPx * 0.62;
  const stepX = Math.max(mix(8, 24, spacing / 100), glyphW * 1.08);
  const stepY = Math.max(mix(9, 26, spacing / 100), fontPx * 1.12);

  for (let y = stepY * 0.5; y < h; y += stepY) {
    for (let x = stepX * 0.5; x < w; x += stepX) {
      const sx = Math.min(sampleW - 1, Math.floor((x / w) * sampleW));
      const sy = Math.min(sampleH - 1, Math.floor((y / h) * sampleH));
      const si = (sy * sampleW + sx) * 4;
      const L = (0.299 * src[si] + 0.587 * src[si + 1] + 0.114 * src[si + 2]) / 255;
      const raw = darkInk ? 1 - L : L;
      const norm =
        high - low < 0.025 ? raw : clamp(darkInk ? (high - L) / (high - low) : (L - low) / (high - low), 0, 1);
      const m = 0.72 + 0.14 * s;
      const t = raw * (1 - m) + norm * m;
      const lev = clamp((t - 0.22 * s) / (1 - 0.3 * s || 1), 0, 1);
      const tone = lev * (1 - s) + smoothstep(0, 1, lev) * s;
      if (tone <= 0.02) continue;
      const ch = ASCII_RAMP[Math.round(tone * 16)];
      if (!ch || ch === " ") continue;
      const alpha = clamp((0.12 + 0.7 * tone) * (0.72 + 0.28 * s), 0.06, 0.94);
      ctx.fillStyle = `rgba(${src[si]}, ${src[si + 1]}, ${src[si + 2]}, ${alpha.toFixed(3)})`;
      ctx.fillText(ch, x, y);
    }
  }
  ctx.restore();
}

export function computeDotMatrixPattern(
  xPx,
  yPx,
  width,
  height,
  timeSec,
  { pattern = "fbm", pitch = 20 } = {}
) {
  const t = reducedMotion() ? 0 : timeSec;
  const cx = width * 0.5;
  const cy = height * 0.5;
  const dx = xPx - cx;
  const dy = yPx - cy;
  const dist = Math.hypot(dx, dy);
  const edgeDist = Math.min(xPx, width - xPx, yPx, height - yPx);
  const vignette = 0.45 + 0.55 * smoothstep(8, 72, edgeDist);
  let wave = 0.5;
  if (pattern === "ripple") {
    wave = 0.5 + 0.5 * Math.sin(dist * 0.045 - t * 3.1);
  } else if (pattern === "helix") {
    wave = 0.5 + 0.5 * Math.sin(xPx * 0.032 + Math.sin(yPx * 0.045 + t * 2.1) * 1.8 - t * 1.9);
  } else if (pattern === "spiral") {
    const ang = Math.atan2(dy, dx);
    wave = 0.5 + 0.5 * Math.sin(ang * 3 + dist * 0.036 - t * 2.7);
  } else if (pattern === "domainWarp") {
    const wx = xPx + 28 * Math.sin(yPx * 0.022 + t * 1.3);
    const wy = yPx + 28 * Math.cos(xPx * 0.022 - t * 1.1);
    wave = 0.5 + 0.5 * Math.sin(wx * 0.03 + wy * 0.026 + t * 1.5);
  } else if (pattern === "sinePlasma") {
    wave =
      0.5 +
      0.25 * Math.sin(xPx * 0.028 + t * 1.7) +
      0.25 * Math.cos(yPx * 0.031 - t * 1.4);
  } else {
    // "fbm" smooth 2-octave trigonometric noise
    const n1 = Math.sin(xPx * 0.021 + t * 1.1) * Math.cos(yPx * 0.019 - t * 0.9);
    const n2 = 0.5 * Math.sin(xPx * 0.047 - yPx * 0.039 + t * 1.8);
    wave = clamp(0.5 + 0.36 * (n1 + n2), 0, 1);
  }
  const intensity = clamp(wave * vignette, 0, 1);
  const maxR = 0.15 * pitch;
  return {
    intensity: Number(intensity.toFixed(4)),
    radiusPx: Number(mix(0.55, maxR, intensity).toFixed(3)),
  };
}

/* ============================================================================
 * 4. 3D Holographic Tilt/Flip & Book-Fan Card Pose Controllers
 * ========================================================================== */

export function computeBookFanLayers(
  pageCount = 4,
  { open = false, maxAngleDeg = 42, hinge = "left", decay = 0.7, stepDelayMs = 28 } = {}
) {
  const sign = hinge === "left" ? -1 : 1;
  const axis = hinge === "top" ? "rotateX" : "rotateY";
  const layers = [];
  const total = pageCount + 1;
  for (let n = 0; n <= pageCount; n++) {
    const angle = open && !reducedMotion() ? maxAngleDeg * decay ** n : 0;
    const prevAngle = n === 0 ? angle : open && !reducedMotion() ? maxAngleDeg * decay ** (n - 1) : 0;
    const gap = Math.abs(prevAngle - angle);
    const spineShade = n === 0 ? 0 : clamp(gap / 6, 0, 1) * Math.max(0, 1 - gap / 30);
    layers.push({
      index: n,
      role: n === 0 ? "cover" : "page",
      zOffsetPx: Number(((total - n) * 0.6).toFixed(2)),
      transform: `${axis}(${(sign * angle).toFixed(2)}deg)`,
      delayMs: open ? n * stepDelayMs : (pageCount - n) * stepDelayMs,
      spineShadeOpacity: Number(spineShade.toFixed(3)),
    });
  }
  return layers;
}

export function bindHoloCard(
  outerWrapper,
  cardEl,
  faceEl = cardEl,
  { maxTiltDeg = 12, idleSway = true, flippable = false } = {}
) {
  let targetRx = 0;
  let targetRy = 0;
  let rx = 0;
  let ry = 0;
  let vx = 0;
  let vy = 0;
  let lx = 34;
  let ly = 22;
  let targetLx = 34;
  let targetLy = 22;
  let vLx = 0;
  let vLy = 0;
  let hoverOn = 0;
  let hovered = false;
  let flipped = false;
  let flipDeg = 0;
  let vFlip = 0;
  let raf = 0;
  let lastTs = 0;

  const step = (now) => {
    const dt = lastTs ? Math.min(0.05, (now - lastTs) / 1000) : 1 / 60;
    lastTs = now;
    const t = now / 1000;
    const rm = reducedMotion();
    let goalRx = targetRx;
    let goalRy = targetRy;
    let goalLx = targetLx;
    let goalLy = targetLy;
    if (!hovered && idleSway && !rm) {
      goalRx = 2.2 * Math.sin(0.9 * t + 0.6) + 0.8 * Math.sin(2.3 * t);
      goalRy = 3.2 * Math.sin(0.7 * t) + 0.9 * Math.sin(1.9 * t + 1.2);
      goalLx = 34 + goalRy * 3;
      goalLy = 22 - goalRx * 3;
    }
    if (rm) {
      rx = ry = 0;
      flipDeg = flipped ? 180 : 0;
      lx = goalLx;
      ly = goalLy;
    } else {
      vx += (140 * (goalRx - rx) - 15 * vx) * dt;
      vy += (140 * (goalRy - ry) - 15 * vy) * dt;
      rx += vx * dt;
      ry += vy * dt;
      vLx += (160 * (goalLx - lx) - 25.3 * vLx) * dt;
      vLy += (160 * (goalLy - ly) - 25.3 * vLy) * dt;
      lx += vLx * dt;
      ly += vLy * dt;
      const goalFlip = flipped ? 180 : 0;
      vFlip += (70 * (goalFlip - flipDeg) - 11 * vFlip) * dt;
      flipDeg += vFlip * dt;
    }
    hoverOn += ((hovered ? 1 : 0) - hoverOn) * (1 - Math.exp(-7 * dt));
    const liftZ = Math.abs(Math.sin((flipDeg * Math.PI) / 180)) * 40;
    cardEl.style.transform = `translateZ(${liftZ.toFixed(1)}px) rotateX(${rx.toFixed(2)}deg) rotateY(${(ry + flipDeg).toFixed(2)}deg)`;
    faceEl.style.setProperty("--lx", `${lx.toFixed(1)}%`);
    faceEl.style.setProperty("--ly", `${ly.toFixed(1)}%`);
    faceEl.style.setProperty("--holo-on", hoverOn.toFixed(3));
    const atRest =
      !hovered &&
      (!idleSway || rm) &&
      Math.hypot(vx, vy, vFlip) < 0.05 &&
      Math.abs((flipped ? 180 : 0) - flipDeg) < 0.1 &&
      hoverOn < 0.01;
    raf = atRest ? 0 : requestAnimationFrame(step);
  };

  const ensureLoop = () => {
    if (!raf) {
      lastTs = 0;
      raf = requestAnimationFrame(step);
    }
  };

  const onMove = (e) => {
    const r = outerWrapper.getBoundingClientRect();
    const fx = clamp((e.clientX - r.left) / (r.width || 1), 0, 1);
    const fy = clamp((e.clientY - r.top) / (r.height || 1), 0, 1);
    hovered = true;
    targetRy = (fx * 2 - 1) * maxTiltDeg;
    targetRx = -(fy * 2 - 1) * maxTiltDeg;
    targetLx = fx * 100;
    targetLy = fy * 100;
    ensureLoop();
  };
  const onLeave = () => {
    hovered = false;
    targetRx = targetRy = 0;
    targetLx = 34;
    targetLy = 22;
    ensureLoop();
  };
  const onFlip = () => {
    if (!flippable) return;
    flipped = !flipped;
    ensureLoop();
  };
  outerWrapper.addEventListener("pointermove", onMove);
  outerWrapper.addEventListener("pointerleave", onLeave);
  if (flippable) outerWrapper.addEventListener("click", onFlip);
  if (idleSway && !reducedMotion()) ensureLoop();
  return () => {
    if (raf) cancelAnimationFrame(raf);
    outerWrapper.removeEventListener("pointermove", onMove);
    outerWrapper.removeEventListener("pointerleave", onLeave);
    if (flippable) outerWrapper.removeEventListener("click", onFlip);
  };
}

/* ============================================================================
 * 5. Scroll-Driven 100svh Card Progressions & Cylindrical 3D Ring Poses
 * ========================================================================== */

export const scrollCardTransforms = {
  shouldPin: (viewportHeight) => viewportHeight >= 560 && !reducedMotion(),
  stacked(index, totalCount, scrollSinceStuckPx, stepDistancePx = 752) {
    const k = clamp(scrollSinceStuckPx / stepDistancePx, 0, Math.max(0, totalCount - 1 - index));
    return { scale: 1 - k * 0.05, dimOpacity: k * 0.12, stickyTopOffsetPx: index * 16 };
  },
  deck(index, progressCards) {
    const t = clamp(progressCards - index, 0, 1);
    const side = index % 2 === 0 ? 1 : -1;
    return {
      x: side * t * t * 1000,
      y: t * (160 * t - 40),
      rotateDeg: side * t * 16,
      hidden: t >= 1,
    };
  },
  coverFlow(index, continuousIndex) {
    const r = Math.max(0, continuousIndex);
    const c = Math.floor(r) + smoothstep(0, 1, r - Math.floor(r));
    const d = index - c;
    return {
      x: d * 260,
      rotateYDeg: clamp(d, -1, 1) * -30,
      scale: Math.max(0.6, 1 - Math.abs(d) * 0.2),
      dimOpacity: Math.min(Math.abs(d), 3) * 0.15,
      hidden: Math.abs(d) > 3.5,
    };
  },
};

export function computeRingCardPose(
  index,
  count,
  { offsetPx = 0, cardWidth = 180, gap = 18, bend = 1, pIn = 860, pOut = 1500, maxBlur = 14, frameWidth = 1200 } = {}
) {
  const step = cardWidth + gap;
  const totalLen = count * step;
  const radius = totalLen / (2 * Math.PI);
  let s = (index * step - offsetPx) % totalLen;
  if (s >= totalLen / 2) s -= totalLen;
  if (s < -totalLen / 2) s += totalLen;
  const c = bend / radius;
  const angleRad = s * c;
  const x = Math.abs(c) < 1e-5 ? s : Math.sin(angleRad) / c;
  const z = Math.abs(c) < 1e-5 ? 0 : (1 - Math.cos(angleRad)) / c;
  const P = mix(pIn, pOut, (1 - bend) / 2);
  const depth = P - z;
  const visible = depth >= 140;
  const screenX = visible ? (x * P) / depth : 0;
  const back = clamp(-z / (2 * radius), 0, 1);
  const blurSide = maxBlur * smoothstep(110, frameWidth / 2, Math.abs(screenX)) ** 1.4;
  const blurDepth = maxBlur * smoothstep(0.25, 0.8, back) ** 1.2;
  return {
    x,
    z,
    rotateYRad: angleRad,
    perspectivePx: P,
    screenX,
    visible,
    dofBlurPx: bend < 0 ? Math.max(blurSide, blurDepth) : 0,
    farFade: bend < 0 ? 0.5 * smoothstep(0.3, 1, back) : 0,
  };
}

/* ============================================================================
 * 6. Tactile Card-Delete Geometry (Sticker-Peel Mesh & Rigid-Block Shatter)
 *    + WebGL2 Fullscreen-Triangle Fragment Runner & Shaders
 * ========================================================================== */

export function computeStickerPeelVertex(
  px,
  py,
  progress,
  { originX = 432, originY = 0, dirX = -0.48, dirY = 0.88, reach = 460, cylR = 20, wideR = 420 } = {}
) {
  const len = Math.hypot(dirX, dirY) || 1;
  const ux = dirX / len;
  const uy = dirY / len;
  const p = clamp(progress, 0, 1);
  const line = reach * p * p * (1.6 - 0.6 * p);
  const proj = (px - originX) * ux + (py - originY) * uy;
  const e = line - proj;
  if (e <= 0) return { x: px, y: py, z: 0, normalZ: 1, peeled: false };
  const bendAngle = mix(1.3, 1.8, p);
  const cylArc = cylR * bendAngle;
  let along;
  let z;
  let theta;
  if (e <= cylArc) {
    theta = e / cylR;
    along = line - cylR * Math.sin(theta);
    z = cylR * (1 - Math.cos(theta));
  } else {
    const rem = e - cylArc;
    const phi = bendAngle + rem / wideR;
    const endAlong = line - cylR * Math.sin(bendAngle);
    const endZ = cylR * (1 - Math.cos(bendAngle));
    along = endAlong - wideR * (Math.sin(phi) - Math.sin(bendAngle));
    z = endZ + wideR * (Math.cos(bendAngle) - Math.cos(phi));
    theta = Math.min(Math.PI, phi);
  }
  const delta = along - proj;
  return { x: px + ux * delta, y: py + uy * delta, z, normalZ: Math.cos(theta), peeled: true };
}

export function stepBlockShatter(blocks, dt, floorY, gravity = 2300) {
  for (const b of blocks) {
    b.age += dt;
    if (b.age < b.delay) continue;
    b.vy += gravity * dt;
    b.x += b.vx * dt;
    b.y += b.vy * dt;
    b.rot += b.spin * dt;
    if (!b.bounced && b.y >= floorY) {
      b.y = floorY;
      b.vy = -Math.abs(b.vy) * 0.42;
      b.vx *= 0.6;
      b.spin *= 0.4;
      b.bounced = true;
    }
    b.alpha = b.age > 0.95 ? clamp(1 - (b.age - 0.95) / 0.3, 0, 1) : 1;
  }
  return blocks;
}

export const GLSL_SHADERS = {
  fullscreenVert: `#version 300 es
    out vec2 vUv;
    void main() {
      vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
      vUv = p;
      gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
    }`,

  // Crease-free log-sum-exp smooth edge depth + integer-harmonic wave light + Bayer 8x8 pixel patches
  bentoWaveFrag: `#version 300 es
    precision highp float;
    in vec2 vUv;
    out vec4 fragColor;
    uniform vec2 uSize;
    uniform vec2 uPointer;
    uniform float uLoop;
    uniform float uHover;
    uniform float uHueWidth;
    uniform vec3 uBase;
    uniform vec3 uStain;
    uniform vec3 uHueA;
    uniform vec3 uHueB;
    uniform vec3 uBright;

    float turn(float n) { return 6.2831853 * n * uLoop; }
    float bayer4(ivec2 c) {
      int x = c.x & 3, y = c.y & 3;
      int idx = y * 4 + x;
      int m[16] = int[16](0,8,2,10,12,4,14,6,3,11,1,9,15,7,13,5);
      return (float(m[idx]) + 0.5) / 16.0;
    }
    void main() {
      vec2 p = vUv * uSize;
      vec4 e = vec4(p.x, uSize.x - p.x, p.y, uSize.y - p.y);
      float K = 18.0;
      float sumExp = exp(-e.x / K) + exp(-e.y / K) + exp(-e.z / K) + exp(-e.w / K);
      float depth = max(-K * log(max(sumExp, 1e-6)), 0.0);

      float fStain = 22.0 * sin(0.009 * p.x + turn(3.0)) * cos(0.007 * p.y - turn(2.0) + 0.6);
      float stain = exp(-max(depth - 10.0 - fStain, 0.0) / (1.6 * uHueWidth));

      float fHue = 18.0 * sin(0.017 * p.x - turn(7.0) + 1.3) + 12.0 * sin(0.021 * p.y + turn(9.0));
      float hue = exp(-max(depth - 4.0 - fHue, 0.0) / uHueWidth) * (0.6 + 0.4 * sin(0.008 * p.x + 0.005 * p.y + turn(5.0)));
      float side = smoothstep(-0.22, 0.22, sin(0.006 * p.x - 0.004 * p.y + turn(3.0)) + 0.4 * sin(0.011 * p.y + turn(4.0)));
      vec3 hueCol = mix(uHueA, uHueB, side);

      float fBr = 9.0 * sin(0.03 * p.x + turn(13.0)) + 7.0 * sin(0.034 * p.y - turn(11.0));
      float br = exp(-max(depth - 2.0 - fBr, 0.0) / (0.4 * uHueWidth)) * pow(0.5 + 0.5 * sin(0.012 * p.x - turn(8.0)), 2.0);

      vec3 col = mix(uBase, uStain, stain * 0.85 * uHover);
      vec3 light = (hueCol * hue * 0.55 + uBright * br * 0.55) * uHover;
      col += 1.0 - exp(-light * 1.15);

      ivec2 cell = ivec2(floor(p / 5.0));
      float lvl = clamp(0.55 * hue + 0.9 * br - 0.12, 0.0, 1.0) * uHover;
      if (lvl > bayer4(cell) + 0.02) col += mix(hueCol, vec3(1.0), 0.45) * 0.16;

      float facing = exp(-pow(length(p - uPointer) / (0.45 * max(uSize.x, uSize.y)), 2.0));
      float sheen = exp(-depth / 7.0) * (0.35 + 0.5 * facing) * uHover;
      col += vec3(sheen * 0.55);
      fragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
    }`,

  // Exponential expanding shockwave halo with single-lens derivative displacement & R/B trace split
  shockwaveHaloFrag: `#version 300 es
    precision highp float;
    in vec2 vUv;
    out vec4 fragColor;
    uniform sampler2D uPage;
    uniform vec2 uSize;
    uniform vec2 uOrigin;
    uniform float uRadius;
    uniform float uStrength;
    uniform vec3 uRing0;
    uniform vec3 uRing1;
    uniform vec3 uRing2;
    uniform vec3 uRing3;

    void main() {
      vec2 p = vUv * uSize;
      vec2 dir = p - uOrigin;
      float dist = length(dir);
      vec2 unit = dist > 0.001 ? dir / dist : vec2(0.0, 1.0);
      float x = (dist - uRadius) / 110.0;
      float z = x * 0.75;
      float edgeGuard = smoothstep(0.0, 56.0, min(min(p.x, uSize.x - p.x), min(p.y, uSize.y - p.y)));
      vec2 push = unit * (7.0 * 2.33 * z * exp(-z * z) * uStrength * edgeGuard) / uSize;

      float rCh = texture(uPage, clamp(vUv - push * 1.08, 0.0, 1.0)).r;
      float gCh = texture(uPage, clamp(vUv - push, 0.0, 1.0)).g;
      float bCh = texture(uPage, clamp(vUv - push * 0.92, 0.0, 1.0)).b;
      vec3 page = vec3(rCh, gCh, bCh);

      float w0 = exp(-pow((x + 1.5) / 0.8, 2.0));
      float w1 = exp(-pow((x + 0.5) / 0.8, 2.0));
      float w2 = exp(-pow((x - 0.5) / 0.8, 2.0));
      float w3 = exp(-pow((x - 1.5) / 0.8, 2.0));
      vec3 ring = (uRing0 * w0 + uRing1 * w1 + uRing2 * w2 + uRing3 * w3) / max(w0 + w1 + w2 + w3, 1e-4);
      float alpha = uStrength * exp(-1.1 * pow(x * 0.5, 2.0));
      vec3 outCol = 1.0 - (1.0 - page) * (1.0 - ring * alpha * 0.45);
      fragColor = vec4(outCol, 1.0);
    }`,

  // Decoded-image glass-refracted reveal (zoom settle 1.10 -> 1.0, mip softness, 26px R/B dispersion, 5 mask modes)
  imageRevealFrag: `#version 300 es
    precision highp float;
    in vec2 vUv;
    out vec4 fragColor;
    uniform sampler2D uImage;
    uniform vec2 uSize;
    uniform float uProgress;
    uniform int uMaskMode;
    uniform vec3 uSurface;

    float hash21(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }
    float vnoise(vec2 p) {
      vec2 i = floor(p), f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash21(i), hash21(i + vec2(1.0, 0.0)), f.x),
        mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), f.x),
        f.y
      );
    }
    void main() {
      float R = clamp(uProgress, 0.0, 1.0);
      vec2 p = vUv * uSize;
      vec2 center = uSize * 0.5;
      float maxR = length(center);
      float mask = R;
      if (uMaskMode == 0) {
        float rad = R * maxR * 1.15;
        mask = smoothstep(rad + 26.0, rad - 10.0, length(p - center));
      } else if (uMaskMode == 1) {
        vec2 cell = mod(p, 20.0) - 10.0;
        mask = smoothstep(length(cell) - 1.5, length(cell) + 1.5, R * 15.0);
      } else if (uMaskMode == 2) {
        mask = R;
      } else if (uMaskMode == 3) {
        float n = 0.65 * vnoise(p * 0.025) + 0.35 * vnoise(p * 0.07);
        mask = smoothstep(n - 0.14, n + 0.14, R * 1.24 - 0.12);
      } else {
        vec2 cid = floor(p / 28.0);
        float delay = 0.45 * hash21(cid);
        mask = smoothstep(delay, delay + 0.55, R);
      }
      float zoom = 1.0 + 0.10 * (1.0 - R);
      vec2 uvZoom = (vUv - 0.5) / zoom + 0.5;
      float bevel = 4.0 * mask * (1.0 - mask);
      vec2 dir = normalize(p - center + vec2(1e-4));
      vec2 disp = dir * (26.0 * bevel * (1.0 - R)) / uSize;
      float lod = 3.0 * pow(max(0.0, 1.0 - R), 0.8);
      float cr = textureLod(uImage, clamp(uvZoom - disp * 1.3, 0.0, 1.0), lod).r;
      float cg = textureLod(uImage, clamp(uvZoom - disp, 0.0, 1.0), lod).g;
      float cb = textureLod(uImage, clamp(uvZoom - disp * 0.7, 0.0, 1.0), lod).b;
      vec3 col = mix(uSurface, vec3(cr, cg, cb), mask);
      fragColor = vec4(col, 1.0);
    }`,

  // Tactile card-delete burn front (anisotropic click distance + FBM noise, warm char band & pale ash rim)
  cardDeleteBurnFrag: `#version 300 es
    precision highp float;
    in vec2 vUv;
    out vec4 fragColor;
    uniform sampler2D uCard;
    uniform vec2 uSize;
    uniform vec2 uClick;
    uniform float uMaxD;
    uniform float uProgress;

    float hash21(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }
    float vnoise(vec2 p) {
      vec2 i = floor(p), f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash21(i), hash21(i + vec2(1.0, 0.0)), f.x),
        mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), f.x),
        f.y
      );
    }
    float fbm(vec2 p) {
      return 0.55 * vnoise(p) + 0.30 * vnoise(p * 2.13) + 0.15 * vnoise(p * 4.27);
    }
    void main() {
      vec2 p = vUv * uSize;
      float level = uProgress * 1.4 - 0.1;
      float field = length((p - uClick) * vec2(1.0, 1.15)) / max(uMaxD, 1.0) + 0.42 * (fbm(0.018 * p) - 0.5);
      if (field < level) discard;
      vec4 base = texture(uCard, vUv);
      float edge = field - level;
      vec3 col = base.rgb;
      float heat = exp(-max(edge - 0.018, 0.0) / 0.028);
      col = mix(col, vec3(0.96, 0.52, 0.14), heat * 0.65);
      float charMask = 1.0 - smoothstep(0.0035, 0.05, edge);
      col = mix(col, vec3(0.169, 0.122, 0.102), charMask);
      float ashMask = 1.0 - smoothstep(0.0, 0.0035, edge);
      col = mix(col, vec3(0.741, 0.702, 0.659), ashMask);
      fragColor = vec4(col, base.a);
    }`,
};

export function mountFragmentCanvas(canvas, fragmentSource, onUniforms) {
  const gl = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true });
  if (!gl) return null;
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const info = gl.getShaderInfoLog(sh);
      gl.deleteShader(sh);
      throw new Error(`Shader compile error: ${info}`);
    }
    return sh;
  };
  const vs = compile(gl.VERTEX_SHADER, GLSL_SHADERS.fullscreenVert);
  const fs = compile(gl.FRAGMENT_SHADER, fragmentSource);
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    throw new Error(`Program link error: ${gl.getProgramInfoLog(prog)}`);
  }
  const vao = gl.createVertexArray();
  let raf = 0;

  const draw = (now) => {
    const dpr = Math.min(2, globalThis.devicePixelRatio || 1);
    const w = Math.round((canvas.clientWidth || 300) * dpr);
    const h = Math.round((canvas.clientHeight || 200) * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    gl.viewport(0, 0, w, h);
    gl.useProgram(prog);
    gl.bindVertexArray(vao);
    const keepRunning = onUniforms?.(gl, prog, now, w, h) !== false && !reducedMotion();
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    raf = keepRunning ? requestAnimationFrame(draw) : 0;
  };

  return {
    wake() {
      if (!raf) raf = requestAnimationFrame(draw);
    },
    stop() {
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    },
    destroy() {
      if (raf) cancelAnimationFrame(raf);
      gl.deleteVertexArray(vao);
      gl.deleteProgram(prog);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
    },
  };
}
