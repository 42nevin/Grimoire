#!/usr/bin/env node
// Real-browser UI motion defect detector & slow-motion frame-by-frame contact-sheet recorder.
// Zero npm dependencies: requires Node.js 18+ (built-in WebSocket or node:http RFC-6455 fallback) and local Chrome/Chromium/Edge.
//
// Audits objective engineering and accessibility defects without imposing subjective curve aesthetics:
//   - scale-from-zero (< 0.5 without origin travel) & non-uniform-scale (aspect distortion >= 1.35x)
//   - scroll-flash-replay (elements already visible >0.8 opacity flashing to <0.25 on scroll trigger)
//   - reduced-motion-ignored (spatial translate/scale/rotate active under prefers-reduced-motion: reduce)
//   - overlay-no-enter, overlay-no-exit, overlay-timer-desync (hardcoded setTimeout truncating exit),
//     overlay-rapid-stuck (stuck open on 60ms rapid open->close), overlay-focus, overlay-scroll-lock
//   - transition-all & large-surface layout-property transitions (width/height/top/left)
//
// Usage:
//   node scripts/motion_audit_probe.mjs <file-or-url> [--audit] [--viewport 1440x900] [--out ./motion-qa] [--json]
//   node scripts/motion_audit_probe.mjs <file-or-url> --action "click:#open" --action "key:Escape" --scroll-film "#hero"
// Exit codes: 0 = zero error-level defects; 1 = error-level motion defect(s) detected; 2 = usage/runtime error.

import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { request as httpRequest } from "node:http";
import { randomBytes } from "node:crypto";

function connectWebSocket(wsUrl) {
  if (typeof WebSocket !== "undefined") {
    const ws = new WebSocket(wsUrl);
    return new Promise((ok, fail) => {
      ws.onopen = () => ok(ws);
      ws.onerror = () => fail(new Error("Failed to connect to Chrome CDP WebSocket."));
    });
  }
  return new Promise((ok, fail) => {
    const u = new URL(wsUrl);
    const key = randomBytes(16).toString("base64");
    const req = httpRequest({
      hostname: u.hostname,
      port: Number(u.port) || 80,
      path: u.pathname + u.search,
      headers: {
        Connection: "Upgrade",
        Upgrade: "websocket",
        "Sec-WebSocket-Version": "13",
        "Sec-WebSocket-Key": key,
      },
    });
    req.on("error", (err) => fail(err));
    req.on("upgrade", (_res, socket, head) => {
      let buf = head && head.length ? Buffer.from(head) : Buffer.alloc(0);
      let fragOp = 0;
      let fragChunks = [];
      const ws = {
        onmessage: null,
        send(text) {
          const payload = Buffer.from(String(text), "utf8");
          const mask = randomBytes(4);
          let hdr;
          if (payload.length < 126) {
            hdr = Buffer.alloc(6);
            hdr[0] = 0x81;
            hdr[1] = 0x80 | payload.length;
            mask.copy(hdr, 2);
          } else if (payload.length < 65536) {
            hdr = Buffer.alloc(8);
            hdr[0] = 0x81;
            hdr[1] = 0x80 | 126;
            hdr.writeUInt16BE(payload.length, 2);
            mask.copy(hdr, 4);
          } else {
            hdr = Buffer.alloc(14);
            hdr[0] = 0x81;
            hdr[1] = 0x80 | 127;
            hdr.writeBigUInt64BE(BigInt(payload.length), 2);
            mask.copy(hdr, 10);
          }
          const masked = Buffer.allocUnsafe(payload.length);
          for (let i = 0; i < payload.length; i++) masked[i] = payload[i] ^ mask[i & 3];
          socket.write(Buffer.concat([hdr, masked]));
        },
        close() {
          try { socket.end(); socket.destroy(); } catch {}
        },
      };
      const drain = () => {
        while (buf.length >= 2) {
          const b0 = buf[0], b1 = buf[1];
          const fin = (b0 & 0x80) !== 0;
          const op = b0 & 0x0f;
          const masked = (b1 & 0x80) !== 0;
          let len = b1 & 0x7f;
          let off = 2;
          if (len === 126) {
            if (buf.length < 4) return;
            len = buf.readUInt16BE(2);
            off = 4;
          } else if (len === 127) {
            if (buf.length < 10) return;
            len = Number(buf.readBigUInt64BE(2));
            off = 10;
          }
          const maskLen = masked ? 4 : 0;
          if (buf.length < off + maskLen + len) return;
          let payload = buf.subarray(off + maskLen, off + maskLen + len);
          if (masked) {
            const m = buf.subarray(off, off + 4);
            const copy = Buffer.allocUnsafe(len);
            for (let i = 0; i < len; i++) copy[i] = payload[i] ^ m[i & 3];
            payload = copy;
          }
          buf = buf.subarray(off + maskLen + len);
          if (op === 0x8) { ws.close(); return; }
          if (op === 0x9) {
            const pong = Buffer.alloc(6 + payload.length);
            pong[0] = 0x8a;
            pong[1] = 0x80 | payload.length;
            const m = randomBytes(4);
            m.copy(pong, 2);
            for (let i = 0; i < payload.length; i++) pong[6 + i] = payload[i] ^ m[i & 3];
            socket.write(pong);
            continue;
          }
          if (op === 0x1 || op === 0x2) { fragOp = op; fragChunks = [Buffer.from(payload)]; }
          else if (op === 0x0) { fragChunks.push(Buffer.from(payload)); }
          if (fin && (op === 0x1 || op === 0x0) && fragOp === 0x1) {
            const full = Buffer.concat(fragChunks).toString("utf8");
            fragChunks = [];
            fragOp = 0;
            if (ws.onmessage) ws.onmessage({ data: full });
          }
        }
      };
      socket.on("data", (chunk) => {
        buf = buf.length ? Buffer.concat([buf, chunk]) : chunk;
        drain();
      });
      if (buf.length) setImmediate(drain);
      ok(ws);
    });
    req.end();
  });
}


const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const withTimeout = (p, ms, label) =>
  Promise.race([p, sleep(ms).then(() => { throw new Error(`${label} timed out after ${ms}ms`); })]);
const LAYOUT_PROPS_RE = /^(width|height|top|left|right|bottom|inset)$/;

function findChrome() {
  if (process.env.CHROME_PATH && existsSync(process.env.CHROME_PATH)) return process.env.CHROME_PATH;
  const platformPaths = {
    darwin: [
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
      "/Applications/Chromium.app/Contents/MacOS/Chromium",
      "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ],
    win32: [
      `${process.env.PROGRAMFILES}\\Google\\Chrome\\Application\\chrome.exe`,
      `${process.env["PROGRAMFILES(X86)"]}\\Google\\Chrome\\Application\\chrome.exe`,
      `${process.env.LOCALAPPDATA}\\Google\\Chrome\\Application\\chrome.exe`,
    ],
  }[process.platform] || [];
  for (const p of platformPaths) if (p && existsSync(p)) return p;
  for (const bin of ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"]) {
    const res = spawnSync(process.platform === "win32" ? "where.exe" : "which", [bin], { encoding: "utf8" });
    if (res.status === 0 && res.stdout.trim()) return res.stdout.trim().split(/\r?\n/)[0];
  }
  throw new Error("Chrome, Chromium, or Edge not found; install one or set CHROME_PATH.");
}

async function launchBrowser() {
  const profile = mkdtempSync(join(tmpdir(), "ui-motion-probe-"));
  const chrome = spawn(
    findChrome(),
    [
      "--headless=new", "--use-mock-keychain", "--password-store=basic",
      "--remote-debugging-port=0", `--user-data-dir=${profile}`,
      "--no-first-run", "--no-default-browser-check", "--disable-extensions",
      "--hide-scrollbars", "--mute-audio", ...(process.platform === "linux" ? ["--no-sandbox", "--disable-dev-shm-usage"] : []), "about:blank",
    ],
    { stdio: "ignore" }
  );
  const portFile = join(profile, "DevToolsActivePort");
  for (let i = 0; i < 300 && !existsSync(portFile); i++) await sleep(100);
  if (!existsSync(portFile)) {
    try { chrome.kill("SIGKILL"); } catch {}
    rmSync(profile, { recursive: true, force: true });
    throw new Error("Chrome did not expose DevToolsActivePort within 30s.");
  }
  const [port, wsPath] = readFileSync(portFile, "utf8").trim().split("\n");
  const ws = await connectWebSocket(`ws://127.0.0.1:${port}${wsPath}`);

  let nextId = 0;
  const pending = new Map();
  const listeners = new Set();
  ws.onmessage = ({ data }) => {
    const msg = JSON.parse(String(data));
    if (msg.id && pending.has(msg.id)) {
      const { ok, fail } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? fail(new Error(msg.error.message)) : ok(msg.result);
    } else {
      for (const fn of listeners) fn(msg);
    }
  };
  const send = (method, params = {}, sessionId) =>
    new Promise((ok, fail) => {
      const id = ++nextId;
      pending.set(id, { ok, fail });
      ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    });

  async function close() {
    const exited = chrome.exitCode !== null ? Promise.resolve() : new Promise((ok) => chrome.once("exit", ok));
    try { await Promise.race([send("Browser.close"), sleep(2000)]); } catch {}
    try { ws.close(); } catch {}
    await Promise.race([exited, sleep(2500)]);
    try { chrome.kill("SIGKILL"); } catch {}
    const profBase = basename(profile);
    if (process.platform !== "win32") {
      const ps = spawnSync("ps", ["-axww", "-o", "pid=,command="], { encoding: "utf8" });
      for (const line of (ps.stdout || "").split("\n")) {
        if (line.includes(profBase)) {
          const pid = Number(line.trim().split(/\s+/)[0]);
          if (pid && pid !== process.pid) {
            try { process.kill(pid, "SIGKILL"); } catch {}
          }
        }
      }
    }
    for (let i = 0; i < 8; i++) {
      try { rmSync(profile, { recursive: true, force: true }); break; } catch { await sleep(200); }
    }
  }
  return { send, listeners, close };
}

const RAF_CLOCK_SHIM = `(() => {
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (cb) => raf(() => cb(performance.now()));
})()`;

const DESCRIBE_ANIMATION_FN = `function () {
  const effect = this.effect, el = effect && effect.target;
  if (!el || !el.getBoundingClientRect) return {};
  let inIframe = false;
  try { inIframe = (el.ownerDocument?.defaultView || window) !== window.top; } catch { inIframe = true; }
  let fixedOrSticky = false;
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    const pos = getComputedStyle(n).position;
    if (pos === 'fixed' || pos === 'sticky') { fixedOrSticky = true; break; }
  }
  const inEscOverlay = Boolean(el.closest && el.closest('[data-mp-esc-target]'));
  const r = el.getBoundingClientRect();
  const label = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + [...el.classList].slice(0, 2).map(c => '.' + c).join('');
  const w = el.offsetWidth || r.width, h = el.offsetHeight || r.height;
  const hasContent = Boolean((el.innerText || '').trim()) || /^(img|picture|video|canvas|svg|iframe)$/i.test(el.tagName) || Boolean(el.querySelector('img, picture, video, canvas, svg, iframe')) || el.childElementCount > 0;
  const frames = effect.getKeyframes ? effect.getKeyframes() : [];
  const props = new Set();
  let minScale = null;
  let hasOriginTranslate = false;
  let nonUniform = null;
  const checkPair = (sx, sy) => {
    if (inIframe || Math.max(w, h) < 80 || !hasContent) return;
    const ax = Math.abs(sx), ay = Math.abs(sy);
    if (Math.max(ax, ay) <= 0.05) return;
    const ratio = Math.max(Math.max(ax, 0.01) / Math.max(ay, 0.01), Math.max(ay, 0.01) / Math.max(ax, 0.01));
    if (ratio >= 1.35 && (!nonUniform || ratio > nonUniform.ratio)) {
      nonUniform = { ratio: Number(ratio.toFixed(2)), sx: Number(ax.toFixed(2)), sy: Number(ay.toFixed(2)) };
    }
  };
  const translateDist = (s, trProp) => {
    let best = 0;
    for (const m of s.matchAll(/translate(?:3d)?\\(\\s*(-?[\\d.]+)px(?:\\s*,\\s*(-?[\\d.]+)px)?/g)) best = Math.max(best, Math.hypot(+m[1], +(m[2] || 0)));
    for (const m of s.matchAll(/translate[XY]\\(\\s*(-?[\\d.]+)px/g)) best = Math.max(best, Math.abs(+m[1]));
    if (trProp && trProp !== 'none') {
      const nums = String(trProp).split(/\\s+/).map((x) => parseFloat(x) || 0);
      best = Math.max(best, Math.hypot(nums[0] || 0, nums[1] || 0));
    }
    return best;
  };
  for (const f of frames) {
    let frameMinScale = null;
    const frameTr = translateDist(String(f.transform || ''), f.translate);
    for (const [k, v] of Object.entries(f)) {
      if (['offset', 'easing', 'composite', 'computedOffset'].includes(k)) continue;
      props.add(k);
      const s = String(v);
      const scales = [];
      for (const m of s.matchAll(/scale(3d)?\\(\\s*(-?[\\d.]+)\\s*(?:,\\s*(-?[\\d.]+))?/g)) {
        const sx = +m[2], sy = m[3] === undefined ? +m[2] : +m[3];
        scales.push(Math.max(Math.abs(sx), Math.abs(sy)));
        checkPair(sx, sy);
      }
      const sxM = /scaleX\\(\\s*(-?[\\d.]+)\\s*\\)/i.exec(s), syM = /scaleY\\(\\s*(-?[\\d.]+)\\s*\\)/i.exec(s);
      if (sxM || syM) checkPair(sxM ? +sxM[1] : 1, syM ? +syM[1] : 1);
      if (k === 'scale' && s !== 'none') {
        const nums = s.split(/\\s+/).map(Number).filter(n => !isNaN(n));
        if (nums.length) {
          scales.push(nums.length === 1 ? Math.abs(nums[0]) : Math.max(Math.abs(nums[0]), Math.abs(nums[1])));
          if (nums.length >= 2) checkPair(nums[0], nums[1]);
        }
      }
      for (const n of scales) {
        minScale = minScale === null ? n : Math.min(minScale, n);
        frameMinScale = frameMinScale === null ? n : Math.min(frameMinScale, n);
      }
    }
    if (frameMinScale !== null && frameMinScale < 0.5 && frameTr >= 24) hasOriginTranslate = true;
  }
  const op0 = frames.length && frames[0].opacity !== undefined ? parseFloat(frames[0].opacity) : NaN;
  const op1 = frames.length && frames[frames.length - 1].opacity !== undefined ? parseFloat(frames[frames.length - 1].opacity) : NaN;
  const wasVis = Boolean(window.__mpWasVisible && window.__mpWasVisible.has(el));
  const flashReplay = Boolean(!inIframe && !fixedOrSticky && wasVis && !isNaN(op0) && !isNaN(op1) && op0 < 0.25 && op1 > 0.75);
  if (this.transitionProperty) props.add(this.transitionProperty);
  return {
    target: label, props: [...props], minScale, hasOriginTranslate, nonUniform,
    flashReplay, inEscOverlay, area: (w * h) / (innerWidth * innerHeight),
    top: r.top + scrollY, inIframe, fixedOrSticky,
  };
}`;

async function openPage(browser, { width, height, reduced = false }) {
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params) => browser.send(method, params, sessionId);
  const page = { send, targetId, animations: [], errors: [], frames: [], loaded: false, recording: null, resolveQueue: Promise.resolve() };
  const onEvent = (msg) => {
    if (msg.sessionId !== sessionId) return;
    const p = msg.params;
    if (msg.method === "Page.loadEventFired") page.loaded = true;
    if (msg.method === "Runtime.exceptionThrown") page.errors.push(p.exceptionDetails.exception?.description || p.exceptionDetails.text);
    if (msg.method === "Runtime.consoleAPICalled" && p.type === "error") {
      page.errors.push(p.args.map((a) => a.value ?? a.description ?? "").join(" "));
    }
    if (msg.method === "Animation.animationStarted") {
      const a = p.animation;
      const rec = {
        type: a.type, name: a.name, duration: a.source?.duration ?? 0, delay: a.source?.delay ?? 0,
        iterations: a.source ? (a.source.iterations ?? Infinity) : 1, target: null, props: [],
        minScale: null, hasOriginTranslate: false, nonUniform: null, flashReplay: false,
        inEscOverlay: false, area: 0, inIframe: false, fixedOrSticky: false,
      };
      page.animations.push(rec);
      page.resolveQueue = page.resolveQueue.then(async () => {
        try {
          const { remoteObject } = await send("Animation.resolveAnimation", { animationId: a.id });
          const { result } = await send("Runtime.callFunctionOn", {
            objectId: remoteObject.objectId, returnByValue: true, functionDeclaration: DESCRIBE_ANIMATION_FN,
          });
          Object.assign(rec, result.value || {});
        } catch {}
      });
    }
  };
  browser.listeners.add(onEvent);
  page.dispose = async () => {
    browser.listeners.delete(onEvent);
    await browser.send("Target.closeTarget", { targetId }).catch(() => {});
  };
  for (const m of ["Page.enable", "Runtime.enable", "Animation.enable", "DOM.enable"]) await send(m);
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  if (reduced) {
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  }
  await send("Page.addScriptToEvaluateOnNewDocument", { source: RAF_CLOCK_SHIM });
  return page;
}

async function evaluate(page, fn, ...args) {
  const { result, exceptionDetails } = await page.send("Runtime.evaluate", {
    expression: `(${fn.toString()})(...${JSON.stringify(args)})`,
    returnByValue: true,
    awaitPromise: true,
  });
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
  return result.value;
}

async function navigate(page, url) {
  page.loaded = false;
  await page.send("Page.navigate", { url });
  for (let i = 0; i < 150 && !page.loaded; i++) await sleep(100);
  if (!page.loaded) throw new Error(`Navigation timed out after 15s: ${url}`);
}

async function settle(page, maxMs = 3000, quietMs = 220) {
  const start = Date.now();
  let quietSince = null;
  while (Date.now() - start < maxMs) {
    const running = await evaluate(
      page,
      () => document.getAnimations().filter((a) => a.playState === "running" && a.effect?.getTiming().iterations !== Infinity).length
    );
    if (running === 0) {
      quietSince ??= Date.now();
      if (Date.now() - quietSince >= quietMs) break;
    } else quietSince = null;
    await sleep(45);
  }
  await Promise.race([page.resolveQueue, sleep(1500)]);
}

function startRecording(page) {
  page.frames = [];
  const state = { on: true };
  state.done = (async () => {
    while (state.on && page.frames.length < 240) {
      try {
        const { data } = await withTimeout(
          page.send("Page.captureScreenshot", { format: "jpeg", quality: 65 }),
          2000,
          "captureScreenshot"
        );
        page.frames.push({ data, t: Date.now() / 1000 });
      } catch {
        await sleep(30);
      }
    }
  })();
  page.recording = state;
}

async function stopRecording(page) {
  if (!page.recording) return;
  page.recording.on = false;
  await Promise.race([page.recording.done, sleep(2500)]);
  page.recording = null;
}

async function writeContactSheet(ctx, frames, t0, label, slow = ctx.slow, maxFrames = 12) {
  if (!frames.length) return null;
  const unique = frames.filter((f, i) => i === 0 || f.data !== frames[i - 1].data);
  const count = Math.min(maxFrames, unique.length);
  const picked = [];
  for (let i = 0; i < count; i++) {
    picked.push(unique[Math.round((i * (unique.length - 1)) / Math.max(1, count - 1))]);
  }
  const cells = picked
    .map((f) => {
      const caption = f.label || `${Math.max(0, Math.round(((f.t - t0) * 1000) / slow))}ms`;
      return `<figure><img src="data:image/jpeg;base64,${f.data}"><figcaption>${caption}</figcaption></figure>`;
    })
    .join("");
  const html = `<!doctype html><meta charset="utf-8"><style>body{margin:0;padding:16px;background:#f2f2ef;font:13px -apple-system,sans-serif;color:#222}h1{font-size:14px;margin:0 0 12px}div{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}figure{margin:0;background:#fff;border:1px solid #d5d7de}img{display:block;width:100%}figcaption{padding:4px 8px;font-variant-numeric:tabular-nums}</style><h1>${label.replace(/</g, "&lt;")} (${count} frames, real-time ms)</h1><div>${cells}</div>`;
  const sheetPage = await openPage(ctx.browser, { width: 1200, height: 800 });
  try {
    await sheetPage.send("Page.navigate", { url: "about:blank" });
    await sleep(80);
    await evaluate(sheetPage, (h) => { document.open(); document.write(h); document.close(); }, html);
    await evaluate(sheetPage, () => Promise.all([...document.images].map((img) => img.decode().catch(() => {}))));
    const height = await evaluate(sheetPage, () => document.documentElement.scrollHeight);
    await sheetPage.send("Emulation.setDeviceMetricsOverride", { width: 1200, height, deviceScaleFactor: 1, mobile: false });
    const { data } = await sheetPage.send("Page.captureScreenshot", { format: "png" });
    const safe = label.replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 44) || "frames";
    const file = join(ctx.out, `${String(++ctx.sheetIndex).padStart(2, "0")}-${safe}.png`);
    writeFileSync(file, Buffer.from(data, "base64"));
    return file;
  } finally {
    await sheetPage.dispose();
  }
}

function auditStylesInPage() {
  const layoutRe = /^(width|height|top|left|right|bottom|inset)$/;
  const out = { transitionAll: [], layoutTransitions: [], reducedMotionRules: 0 };
  const walk = (rules, inReduced) => {
    for (const rule of rules) {
      if (rule.type === CSSRule.MEDIA_RULE) {
        const rm = /prefers-reduced-motion/i.test(rule.conditionText || rule.media?.mediaText || "");
        if (rm) out.reducedMotionRules++;
        walk(rule.cssRules, inReduced || rm);
        continue;
      }
      if (rule.cssRules && rule.type !== CSSRule.STYLE_RULE) {
        walk(rule.cssRules, inReduced);
        continue;
      }
      if (rule.type !== CSSRule.STYLE_RULE || inReduced) continue;
      const s = rule.style;
      const raw = s.transition || s.getPropertyValue("transition") || "";
      const prop = s.transitionProperty || "";
      if (/(^|[\s,])all([\s,]|$)/.test(raw) || prop.split(",").map((x) => x.trim()).includes("all")) {
        out.transitionAll.push(rule.selectorText);
      }
      for (const p of prop.split(",").map((x) => x.trim())) {
        if (layoutRe.test(p)) out.layoutTransitions.push(`${rule.selectorText}: ${p}`);
      }
    }
  };
  for (const sheet of document.styleSheets) {
    try { walk(sheet.cssRules, false); } catch {}
  }
  return out;
}

async function centerOf(page, selector) {
  const box = await evaluate(page, (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  }, selector);
  if (!box) throw new Error(`Selector not found: ${selector}`);
  return box;
}

const dispatchMouse = (page, type, x, y) =>
  page.send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });

function snapshotStyle(selector) {
  const el = document.querySelector(selector);
  if (!el) return "";
  const pick = (e) => {
    const s = getComputedStyle(e);
    return [s.transform, s.scale, s.translate, s.backgroundColor, s.opacity].join("|");
  };
  return [el, ...el.querySelectorAll("*")].slice(0, 16).map(pick).join("§");
}

function parseAction(raw) {
  const idx = raw.indexOf(":");
  const type = idx < 0 ? raw : raw.slice(0, idx);
  const arg = idx < 0 ? "" : raw.slice(idx + 1);
  if (!["click", "hover", "unhover", "spam", "key", "scroll", "wait"].includes(type)) {
    throw new Error(`Unsupported --action '${raw}' (expected click/hover/unhover/spam/key/scroll/wait)`);
  }
  return { raw, type, arg };
}

async function runAction(page, action, ctx) {
  const before = page.animations.length;
  if (action.type === "wait") {
    await sleep(Number(action.arg) || 400);
    return { action: action.raw, animations: [], sheet: null };
  }
  if (action.type === "scroll") {
    await evaluate(page, (y) => scrollTo({ top: y, left: 0, behavior: "instant" }), Number(action.arg) || 0);
    await settle(page);
    return { action: action.raw, animations: page.animations.slice(before).filter((a) => !a.inIframe), sheet: null };
  }
  if (action.type === "spam") {
    const { x, y } = await centerOf(page, action.arg);
    for (let i = 0; i < 5; i++) {
      await dispatchMouse(page, "mousePressed", x, y);
      await dispatchMouse(page, "mouseReleased", x, y);
      await sleep(40);
    }
    await settle(page);
    const anims = page.animations.slice(before).filter((a) => !a.inIframe);
    const counts = {};
    for (const a of anims) if (a.type === "CSSAnimation" && a.target) counts[a.target] = (counts[a.target] || 0) + 1;
    const restarted = Object.entries(counts).filter(([, n]) => n >= 3).map(([t]) => t);
    return { action: action.raw, animations: anims, restarted, sheet: null };
  }

  await page.send("Animation.setPlaybackRate", { playbackRate: 1 / ctx.slow });
  startRecording(page);
  await sleep(100);
  const t0 = Date.now() / 1000;
  let pressFeedback = null;
  if (action.type === "hover" || action.type === "click") {
    const { x, y } = await centerOf(page, action.arg);
    await dispatchMouse(page, "mouseMoved", x, y);
    if (action.type === "click") {
      const base = await evaluate(page, snapshotStyle, action.arg);
      const c0 = page.animations.length;
      await dispatchMouse(page, "mousePressed", x, y);
      await sleep(15 * ctx.slow);
      const pressed = await evaluate(page, snapshotStyle, action.arg);
      pressFeedback = pressed !== base || page.animations.length > c0;
      await sleep(50 * ctx.slow);
      await dispatchMouse(page, "mouseReleased", x, y);
    }
  } else if (action.type === "unhover") {
    await dispatchMouse(page, "mouseMoved", 1, 1);
  } else if (action.type === "key") {
    await page.send("Input.dispatchKeyEvent", {
      type: "keyDown", key: action.arg, code: action.arg, ...(action.arg === "Escape" ? { windowsVirtualKeyCode: 27 } : {}),
    });
    await page.send("Input.dispatchKeyEvent", {
      type: "keyUp", key: action.arg, code: action.arg, ...(action.arg === "Escape" ? { windowsVirtualKeyCode: 27 } : {}),
    });
  }
  await sleep(120);
  await settle(page, 1400 * ctx.slow, 260);
  await stopRecording(page);
  await page.send("Animation.setPlaybackRate", { playbackRate: 1 });
  const sheet = ctx.noSheet ? null : await writeContactSheet(ctx, page.frames, t0, action.raw);
  return {
    action: action.raw,
    pressFeedback,
    animations: page.animations.slice(before).filter((a) => !a.inIframe),
    sheet,
  };
}

async function runScrollFlashCheck(page) {
  const dims = await evaluate(page, () => ({ height: document.documentElement.scrollHeight, view: innerHeight }));
  await evaluate(page, () => {
    const set = new WeakSet();
    const effOp = (el) => {
      let o = 1;
      for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
        const s = getComputedStyle(n);
        if (s.display === "none" || s.visibility === "hidden") return 0;
        o *= Number(s.opacity);
      }
      return o;
    };
    for (const el of document.body.querySelectorAll("*")) {
      const r = el.getBoundingClientRect();
      if (r.width <= 4 || r.height <= 4 || r.top + scrollY < innerHeight * 0.45) continue;
      if (effOp(el) > 0.8) set.add(el);
    }
    window.__mpWasVisible = set;
  });
  const flashReplays = new Set();
  for (let y = dims.view * 0.5, i = 0; y < dims.height && i < 30; y += dims.view * 0.5, i++) {
    const mark = page.animations.length;
    await evaluate(page, (top) => scrollTo({ top, left: 0, behavior: "instant" }), y);
    await sleep(240);
    await Promise.race([page.resolveQueue, sleep(1000)]);
    for (const a of page.animations.slice(mark)) {
      if (!a.inIframe && !a.fixedOrSticky && a.flashReplay && a.iterations !== Infinity && a.target) {
        flashReplays.add(a.target);
      }
    }
  }
  await evaluate(page, () => { delete window.__mpWasVisible; scrollTo({ top: 0, left: 0, behavior: "instant" }); });
  return [...flashReplays];
}

function discoverAuditTargets() {
  const vis = (el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== "none" && s.visibility !== "hidden" && r.width > 4 && r.height > 4;
  };
  const uniqueSel = (el) => {
    if (el.id && document.querySelectorAll(`#${CSS.escape(el.id)}`).length === 1) return `#${CSS.escape(el.id)}`;
    const parts = [];
    for (let n = el; n && n !== document.body && parts.length < 6; n = n.parentElement) {
      let part = n.tagName.toLowerCase();
      const sibs = n.parentElement ? [...n.parentElement.children].filter((c) => c.tagName === n.tagName) : [];
      if (sibs.length > 1) part += `:nth-of-type(${sibs.indexOf(n) + 1})`;
      parts.unshift(part);
      const cand = "body > " + parts.join(" > ");
      if (document.querySelector(cand) === el) return cand;
    }
    return null;
  };
  const overlays = [];
  const triggers = [...document.querySelectorAll("button, [role=button], [aria-haspopup], [popovertarget], [data-modal], [data-dialog], [data-drawer]")].filter(vis);
  for (const el of triggers) {
    if (el.closest("[role=tablist]") || el.tagName === "SUMMARY") continue;
    const label = (el.getAttribute("aria-label") || el.innerText || "").trim().slice(0, 24);
    const hinted = el.hasAttribute("aria-haspopup") || el.hasAttribute("popovertarget") || el.matches("[data-modal],[data-dialog],[data-drawer]") || /(open|menu|settings|filter|details|new|create|share)/i.test(label);
    if (!hinted || /(log ?out|sign ?out)/i.test(label)) continue;
    const s = uniqueSel(el);
    if (s && overlays.length < 8) overlays.push({ selector: s, label });
  }
  return { overlays };
}

async function auditOverlays(page, ctx) {
  const { overlays } = await evaluate(page, discoverAuditTargets);
  const results = [];
  for (const comp of overlays) {
    try {
      await evaluate(page, () => {
        const sel = "dialog, [role=dialog], [role=alertdialog], [role=menu], [popover], [aria-modal=true], [class*=modal i], [class*=drawer i], [class*=popover i], [class*=dropdown i]";
        document.querySelectorAll("[data-mp-seen],[data-mp-active]").forEach((e) => { delete e.dataset.mpSeen; delete e.dataset.mpActive; });
        for (const e of document.querySelectorAll(sel)) {
          const s = getComputedStyle(e), r = e.getBoundingClientRect();
          if (s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity) > 0.02 && r.width > 8) e.dataset.mpSeen = "1";
        }
      });
      const pt = await centerOf(page, comp.selector);
      await page.send("Animation.setPlaybackRate", { playbackRate: 1 / ctx.slow });
      const t0 = Date.now() / 1000;
      startRecording(page);
      await dispatchMouse(page, "mousePressed", pt.x, pt.y);
      await dispatchMouse(page, "mouseReleased", pt.x, pt.y);
      await sleep(30 * ctx.slow);
      const openInfo = await evaluate(page, (trigSel) => {
        const sel = "dialog, [role=dialog], [role=alertdialog], [role=menu], [popover], [aria-modal=true], [class*=modal i], [class*=drawer i], [class*=popover i], [class*=dropdown i]";
        const fresh = [...document.querySelectorAll(sel)].filter((e) => {
          if (e.dataset.mpSeen) return false;
          const s = getComputedStyle(e), r = e.getBoundingClientRect();
          return (s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity) > 0.02 && r.width > 8) || e.getAnimations().length > 0;
        });
        const ov = fresh[0];
        if (!ov) return null;
        ov.dataset.mpActive = "1";
        const anims = document.getAnimations().filter((a) => a.effect?.target && (a.effect.target === ov || ov.contains(a.effect.target)));
        const maxMs = Math.round(Math.max(0, ...anims.map((a) => (Number(a.effect.getTiming().delay) || 0) + (Number(a.effect.getTiming().duration) || 0))));
        const modal = ov.matches("dialog:modal, [aria-modal=true], [role=dialog], [role=alertdialog]");
        return { animations: anims.length, maxMs, modal, focusInside: ov.contains(document.activeElement) };
      }, comp.selector);
      await settle(page, 1400 * ctx.slow, 250);
      await stopRecording(page);
      if (!openInfo) {
        await page.send("Animation.setPlaybackRate", { playbackRate: 1 });
        continue;
      }
      const openSheet = await writeContactSheet(ctx, page.frames, t0, `open_${comp.label || comp.selector}`);
      if (openSheet) ctx.sheets.push(openSheet);

      // Probe Escape close & hardcoded setTimeout truncation under slow playback.
      const startClose = Date.now();
      await page.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
      await page.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
      await sleep(35);
      const earlyClose = await evaluate(page, () => {
        const ov = document.querySelector("[data-mp-active]");
        if (!ov) return { visible: false, animations: 0, maxMs: 0 };
        const anims = document.getAnimations().filter((a) => a.effect?.target && (a.effect.target === ov || ov.contains(a.effect.target)));
        const maxMs = Math.round(Math.max(0, ...anims.map((a) => (Number(a.effect.getTiming().delay) || 0) + (Number(a.effect.getTiming().duration) || 0))));
        const s = getComputedStyle(ov), r = ov.getBoundingClientRect();
        return { visible: s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity) > 0.02 && r.width > 8, animations: anims.length, maxMs };
      });
      await settle(page, 1200 * ctx.slow, 240);
      const actualCloseElapsed = Date.now() - startClose;
      const afterClose = await evaluate(page, (trigSel) => {
        const ov = document.querySelector("[data-mp-active]");
        const trig = document.querySelector(trigSel);
        const vis = ov ? (() => { const s = getComputedStyle(ov), r = ov.getBoundingClientRect(); return s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity) > 0.02 && r.width > 8; })() : false;
        return { visible: vis, focusReturned: document.activeElement === trig };
      }, comp.selector);
      await page.send("Animation.setPlaybackRate", { playbackRate: 1 });

      const timerDesync =
        ctx.slow > 1 &&
        earlyClose.animations > 0 &&
        earlyClose.maxMs >= 80 &&
        !afterClose.visible &&
        actualCloseElapsed < earlyClose.maxMs * ctx.slow * 0.6;

      // Rapid 60ms open -> Escape interruption test.
      let rapidStuck = false;
      if (!afterClose.visible) {
        await dispatchMouse(page, "mousePressed", pt.x, pt.y);
        await dispatchMouse(page, "mouseReleased", pt.x, pt.y);
        await sleep(60);
        await page.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
        await page.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
        await settle(page, 1500, 200);
        rapidStuck = await evaluate(page, () => {
          const ov = document.querySelector("[data-mp-active]");
          if (!ov) return false;
          const s = getComputedStyle(ov), r = ov.getBoundingClientRect();
          return s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity) > 0.02 && r.width > 8;
        });
      }

      results.push({
        ...comp,
        open: openInfo,
        close: earlyClose,
        closedByEsc: !afterClose.visible,
        focusReturned: afterClose.focusReturned,
        timerDesync,
        rapidStuck,
      });
    } catch {}
  }
  return results;
}

async function runScrollFilm(page, ctx, selector) {
  const span = await evaluate(page, (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const top = el.getBoundingClientRect().top + scrollY;
    const range = el.offsetHeight - innerHeight;
    return range > 40 ? { from: top, to: top + range } : { from: Math.max(0, top - innerHeight * 0.5), to: top + el.offsetHeight };
  }, selector);
  if (!span) throw new Error(`--scroll-film target not found: ${selector}`);
  const frames = [];
  for (let i = 0; i <= 11; i++) {
    const p = i / 11;
    await evaluate(page, (y) => scrollTo({ top: y, left: 0, behavior: "instant" }), span.from + (span.to - span.from) * p);
    await sleep(350);
    const { data } = await page.send("Page.captureScreenshot", { format: "jpeg", quality: 65 });
    frames.push({ data, label: `${Math.round(p * 100)}%`, t: 0 });
  }
  await evaluate(page, (y) => scrollTo({ top: y, left: 0, behavior: "instant" }), span.from + (span.to - span.from) * 0.5);
  await sleep(350);
  const { data } = await page.send("Page.captureScreenshot", { format: "jpeg", quality: 65 });
  frames.push({ data, label: "rewind 50%", t: 0 });
  const sheet = await writeContactSheet(ctx, frames, 0, `scroll_${selector}`, 1, 13);
  if (sheet) ctx.sheets.push(sheet);
  return sheet;
}

function evaluateIssues(report) {
  const issues = [];
  const add = (level, code, message, items = []) => {
    if (items.length) issues.push({ level, code, message, items: [...new Set(items)].slice(0, 8) });
  };
  const allAnims = [...report.loadAnimations, ...report.actions.flatMap((a) => a.animations)];
  add(
    "error",
    "scale-from-zero",
    "Large surface (>2% viewport) scales from near zero without origin travel; enter from scale(0.93-0.97) + opacity.",
    allAnims.filter((a) => a.area > 0.02 && a.minScale !== null && (a.minScale < 0.15 || (a.minScale < 0.5 && !a.hasOriginTranslate))).map((a) => a.target || a.name)
  );
  add(
    "error",
    "non-uniform-scale",
    "Content-bearing surface undergoes non-uniform scale distortion (>=1.35x); use uniform scale + clip-path: inset(...) instead.",
    allAnims.filter((a) => a.nonUniform && a.nonUniform.ratio >= 1.35).map((a) => `${a.target || a.name} (${a.nonUniform.sx}x${a.nonUniform.sy})`)
  );
  add(
    "error",
    "scroll-flash-replay",
    "Elements already visible prior to scrolling flashed transparent (<0.25) to replay entrance; pre-hide scroll-reveal targets synchronously before first paint.",
    report.scrollFlashReplays
  );
  add(
    "error",
    "reduced-motion-ignored",
    "Spatial translate/scale/rotate animations remain active under prefers-reduced-motion: reduce.",
    report.reducedMotionLeaks
  );
  add(
    "warn",
    "transition-all",
    "Stylesheet uses 'transition: all'; enumerate exact compositor properties.",
    report.styles.transitionAll
  );
  add(
    "warn",
    "layout-props",
    "Transitioning layout geometry (width/height/top/left) causes per-frame reflow.",
    report.styles.layoutTransitions
  );
  for (const ov of report.overlayAudits) {
    const label = ov.label || ov.selector;
    if (ov.open.animations === 0) add("error", "overlay-no-enter", "Overlay opens instantaneously without enter transition.", [label]);
    if (ov.closedByEsc && ov.close.animations === 0) add("error", "overlay-no-exit", "Overlay vanishes immediately on close without exit transition.", [label]);
    if (ov.timerDesync) add("warn", "overlay-timer-desync", "Overlay exit truncated early by hardcoded setTimeout; await transitionend with cancellable fallback.", [label]);
    if (ov.rapidStuck) add("error", "overlay-rapid-stuck", "Overlay stuck open after 60ms rapid open -> Escape interruption.", [label]);
    if (ov.open.modal && ov.closedByEsc && (!ov.open.focusInside || !ov.focusReturned)) {
      add("warn", "overlay-focus", "Modal dialog failed to move focus inside on open or restore trigger focus on close.", [label]);
    }
  }
  return issues;
}

function parseCli(argv) {
  const opts = { actions: [], scrollFilms: [], audit: false, viewport: "1440x900", out: "motion-qa", slow: 10, json: false, target: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--action") opts.actions.push(parseAction(argv[++i]));
    else if (a === "--scroll-film") opts.scrollFilms.push(argv[++i]);
    else if (a === "--audit") opts.audit = true;
    else if (a === "--viewport") opts.viewport = argv[++i];
    else if (a === "--out") opts.out = argv[++i];
    else if (a === "--slow") opts.slow = Math.max(1, Number(argv[++i]) || 10);
    else if (a === "--json") opts.json = true;
    else if (a === "--help" || a === "-h") { opts.help = true; return opts; }
    else if (!a.startsWith("-") && !opts.target) opts.target = a;
    else throw new Error(`Unknown option: ${a}`);
  }
  if (!opts.target) throw new Error("Missing target HTML path or URL.");
  const [w, h] = opts.viewport.split("x").map(Number);
  if (!w || !h) throw new Error("--viewport must be WIDTHxHEIGHT (e.g. 1440x900 or 390x844).");
  opts.width = w;
  opts.height = h;
  return opts;
}

async function runProbe(opts) {
  const url = /^(https?|file):/.test(opts.target) ? opts.target : pathToFileURL(resolve(opts.target)).href;
  if (url.startsWith("file:") && !existsSync(new URL(url))) throw new Error(`File not found: ${opts.target}`);
  const out = resolve(opts.out);
  mkdirSync(out, { recursive: true });

  const browser = await launchBrowser();
  const ctx = { browser, out, slow: opts.slow, sheetIndex: 0, sheets: [] };
  const report = {
    url, viewport: opts.viewport, styles: null, loadAnimations: [],
    scrollFlashReplays: [], actions: [], overlayAudits: [], reducedMotionLeaks: [],
    sheets: [], errors: [], issues: [],
  };

  try {
    const page = await openPage(browser, opts);
    await page.send("Animation.setPlaybackRate", { playbackRate: 1 / ctx.slow });
    const t0 = Date.now() / 1000;
    await navigate(page, url);
    startRecording(page);
    await settle(page, 3000 * ctx.slow, 260);
    await stopRecording(page);
    await page.send("Animation.setPlaybackRate", { playbackRate: 1 });
    report.loadAnimations = page.animations.filter((a) => !a.inIframe);
    const entrySheet = await writeContactSheet(ctx, page.frames, t0, "initial_entrance");
    if (entrySheet) ctx.sheets.push(entrySheet);

    report.styles = await evaluate(page, auditStylesInPage);
    report.scrollFlashReplays = await runScrollFlashCheck(page);
    if (opts.audit) report.overlayAudits = await auditOverlays(page, ctx);
    for (const act of opts.actions) {
      const res = await runAction(page, act, ctx);
      report.actions.push(res);
      if (res.sheet) ctx.sheets.push(res.sheet);
    }
    for (const sf of opts.scrollFilms) await runScrollFilm(page, ctx, sf);
    report.errors = page.errors.slice(0, 5);
    await page.dispose();

    // Reduced-motion verification pass.
    const reduced = await openPage(browser, { ...opts, reduced: true });
    await navigate(reduced, url);
    await settle(reduced, 2500, 200);
    for (const act of opts.actions) {
      try { await runAction(reduced, act, { ...ctx, slow: 1, noSheet: true }); } catch {}
    }
    const moving = reduced.animations.filter(
      (a) =>
        !a.inIframe &&
        a.duration > 0 &&
        (a.props.some((p) => /transform|translate|scale|rotate/i.test(p)) ||
          (a.type === "CSSTransition" && /transform|translate|scale|rotate/i.test(a.name)))
    );
    report.reducedMotionLeaks = [...new Set(moving.map((a) => a.target || a.name))];
    await reduced.dispose();
  } finally {
    await browser.close();
  }

  report.sheets = ctx.sheets;
  report.issues = evaluateIssues(report);
  writeFileSync(join(out, "report.json"), JSON.stringify(report, null, 2));
  return report;
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  (async () => {
    let opts;
    try {
      opts = parseCli(process.argv.slice(2));
    } catch (err) {
      console.error(`${err.message}\nUsage: node scripts/motion_audit_probe.mjs <file-or-url> [--audit] [--action click:#id] [--viewport 1440x900] [--out ./motion-qa] [--json]`);
      process.exit(2);
    }
    if (opts.help) {
      console.log("Usage: node scripts/motion_audit_probe.mjs <file-or-url> [--audit] [--action click:#id] [--scroll-film #hero] [--viewport 1440x900] [--out ./motion-qa] [--json]");
      process.exit(0);
    }
    const report = await runProbe(opts);
    if (opts.json) {
      console.log(JSON.stringify(report, null, 2));
    } else {
      console.log(`Motion Audit Probe: ${report.url} (${report.viewport})`);
      if (!report.issues.length) console.log("  PASS: 0 engineering motion defects detected.");
      for (const iss of report.issues) {
        console.log(`  [${iss.level.toUpperCase()}] ${iss.code}: ${iss.message} (${iss.items.join(", ")})`);
      }
      if (report.sheets.length) console.log(`  Contact sheets (${report.sheets.length}): ${report.sheets.join(", ")}`);
    }
    process.exit(report.issues.some((i) => i.level === "error") ? 1 : 0);
  })().catch((err) => {
    console.error(`motion_audit_probe error: ${err?.message || err}`);
    process.exit(2);
  });
}
