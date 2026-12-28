#!/usr/bin/env node
// Multi-viewport screenshot capture, rendered DOM layout lint, multi-screen image stitcher,
// and 4-panel reference-vs-build pixel comparison tool.
// Zero npm dependencies: requires Node.js 18+ (built-in WebSocket or node:http RFC-6455 fallback) and local Chrome/Chromium/Edge.
//
// Usage:
//   node scripts/visual_capture_compare.mjs page.html --size desktop,mobile --out ./shots
//   node scripts/visual_capture_compare.mjs page.html --size 1440x900 --compare ref.png --out ./shots
//   node scripts/visual_capture_compare.mjs --stitch m1.png --stitch m2.png --columns 1 --out ./shots

import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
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

import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, extname, join, resolve } from "node:path";

const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));

const MIME_MAP = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ttf": "font/ttf",
};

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
  const profile = mkdtempSync(join(tmpdir(), "ui-visual-capture-"));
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

async function openTab(browser, width, height, scale = 1) {
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (m, p) => browser.send(m, p, sessionId);
  const tab = { send, targetId, loaded: false, errors: [] };
  const onEvent = (msg) => {
    if (msg.sessionId !== sessionId) return;
    if (msg.method === "Page.loadEventFired") tab.loaded = true;
    if (msg.method === "Runtime.exceptionThrown") {
      tab.errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
    }
    if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
      tab.errors.push(msg.params.args.map((a) => a.value ?? a.description ?? "").join(" "));
    }
  };
  browser.listeners.add(onEvent);
  tab.dispose = async () => {
    browser.listeners.delete(onEvent);
    await browser.send("Target.closeTarget", { targetId }).catch(() => {});
  };
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {
    width, height, deviceScaleFactor: scale, mobile: width < 600,
  });
  return tab;
}

async function evalInTab(tab, fn, ...args) {
  const { result, exceptionDetails } = await tab.send("Runtime.evaluate", {
    expression: `(${fn.toString()})(...${JSON.stringify(args)})`,
    returnByValue: true,
    awaitPromise: true,
  });
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
  return result.value;
}

async function startLocalStaticServer(rootDir) {
  const resolvedRoot = resolve(rootDir);
  const server = createServer((req, res) => {
    const rawPath = decodeURIComponent((req.url || "/").split("?")[0]);
    const candidate = resolve(resolvedRoot, "." + rawPath);
    if (!candidate.startsWith(resolvedRoot) || !existsSync(candidate) || statSync(candidate).isDirectory()) {
      res.writeHead(404);
      res.end("Not found");
      return;
    }
    const mime = MIME_MAP[extname(candidate).toLowerCase()] || "application/octet-stream";
    res.writeHead(200, { "Content-Type": mime, "Cache-Control": "no-store" });
    res.end(readFileSync(candidate));
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  const addr = server.address();
  return {
    baseUrl: `http://127.0.0.1:${addr.port}`,
    close: () => new Promise((ok) => server.close(ok)),
  };
}

function parseSizeSpec(raw) {
  const full = raw.endsWith(":full");
  const core = full ? raw.slice(0, -5) : raw;
  if (core === "desktop") return { label: full ? "desktop-full" : "desktop", width: 1440, height: 900, full };
  if (core === "mobile" || core === "phone") return { label: full ? "mobile-full" : "mobile", width: 390, height: 844, full };
  const m = core.match(/^(\d+)x(\d+)$/i);
  if (!m) throw new Error(`Invalid --size '${raw}' (expected desktop, mobile, 1440x900, or 1440x900:full)`);
  return { label: raw.replace(":", "-"), width: Number(m[1]), height: Number(m[2]), full };
}

function toDataUri(filePath) {
  const abs = resolve(filePath);
  if (!existsSync(abs)) throw new Error(`Image file not found: ${filePath}`);
  const mime = MIME_MAP[extname(abs).toLowerCase()] || "image/png";
  return `data:${mime};base64,${readFileSync(abs).toString("base64")}`;
}

async function runSteps(tab, stepsRaw) {
  const parts = stepsRaw.split(";").map((s) => s.trim()).filter(Boolean);
  for (const step of parts) {
    const [verb, ...rest] = step.split(/\s+/);
    const arg = rest.join(" ");
    if (verb === "wait" || verb === "sleep") {
      await sleep(parseFloat(arg) || 300);
    } else if (verb === "scroll") {
      await evalInTab(tab, (dy) => window.scrollBy({ top: dy, behavior: "instant" }), Number(arg) || 400);
      await sleep(120);
    } else if (verb === "key" || verb === "press") {
      await tab.send("Input.dispatchKeyEvent", {
        type: "keyDown", key: arg, code: arg, ...(arg === "Escape" ? { windowsVirtualKeyCode: 27 } : {}),
      });
      await tab.send("Input.dispatchKeyEvent", {
        type: "keyUp", key: arg, code: arg, ...(arg === "Escape" ? { windowsVirtualKeyCode: 27 } : {}),
      });
      await sleep(150);
    } else if (verb === "click" || verb === "hover") {
      const pt = await evalInTab(tab, (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
        const r = el.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      }, arg);
      if (!pt) throw new Error(`Step selector not found: ${arg}`);
      await tab.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: pt.x, y: pt.y });
      if (verb === "click") {
        await tab.send("Input.dispatchMouseEvent", { type: "mousePressed", x: pt.x, y: pt.y, button: "left", clickCount: 1 });
        await tab.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: pt.x, y: pt.y, button: "left", clickCount: 1 });
      }
      await sleep(200);
    }
  }
}

function lintRenderedDom() {
  const lint = [];
  const docEl = document.documentElement;
  if (docEl.scrollWidth > innerWidth + 1) {
    lint.push(`horizontal-overflow: scrollWidth=${docEl.scrollWidth}px exceeds viewport=${innerWidth}px`);
  }
  for (const img of document.images) {
    const r = img.getBoundingClientRect();
    if (r.width > 4 && r.height > 4 && (!img.complete || img.naturalWidth === 0)) {
      lint.push(`broken-image: ${img.getAttribute("src") || "<inline>"}`);
    }
  }
  if (innerWidth < 500) {
    for (const inp of document.querySelectorAll("input, textarea, select")) {
      const s = getComputedStyle(inp), r = inp.getBoundingClientRect();
      if (s.display !== "none" && r.width > 8 && parseFloat(s.fontSize) < 16) {
        lint.push(`mobile-input-sub16px: ${inp.tagName.toLowerCase()}${inp.name ? `[name=${inp.name}]` : ""} (${s.fontSize} triggers iOS auto-zoom)`);
      }
    }
  }
  return lint;
}

async function renderStitchImage(browser, items, columns, outPath) {
  const tab = await openTab(browser, 1600, 900);
  try {
    const payload = items.map((it) => ({ uri: toDataUri(it.path), label: it.label || basename(it.path) }));
    const cols = Math.max(1, columns);
    const html = `<!doctype html><meta charset="utf-8"><style>
      body { margin: 0; padding: ${cols === 1 ? "0" : "16px"}; background: #12141a; font: 13px -apple-system, sans-serif; color: #eef0f4; }
      .grid { display: grid; grid-template-columns: repeat(${cols}, minmax(0, 1fr)); gap: ${cols === 1 ? "0" : "14px"}; align-items: start; }
      figure { margin: 0; background: #1b1e26; border: ${cols === 1 ? "0" : "1px solid #2d3240"}; }
      img { display: block; width: 100%; height: auto; }
      figcaption { padding: 6px 10px; font-weight: 600; display: ${cols === 1 && payload.every((p) => !p.showLabel) ? "none" : "block"}; }
    </style><div class="grid">${payload.map((p, i) => `<figure><img src="${p.uri}">${items[i].label ? `<figcaption>${items[i].label.replace(/</g, "&lt;")}</figcaption>` : ""}</figure>`).join("")}</div>`;
    await tab.send("Page.navigate", { url: "about:blank" });
    await sleep(60);
    await evalInTab(tab, (h) => { document.open(); document.write(h); document.close(); }, html);
    await evalInTab(tab, () => Promise.all([...document.images].map((img) => img.decode().catch(() => {}))));
    const dims = await evalInTab(tab, () => ({
      w: Math.max(320, Math.ceil(document.documentElement.scrollWidth)),
      h: Math.max(200, Math.ceil(document.documentElement.scrollHeight)),
    }));
    await tab.send("Emulation.setDeviceMetricsOverride", { width: dims.w, height: dims.h, deviceScaleFactor: 1, mobile: false });
    const { data } = await tab.send("Page.captureScreenshot", { format: "png" });
    writeFileSync(outPath, Buffer.from(data, "base64"));
    return { file: outPath, width: dims.w, height: dims.h };
  } finally {
    await tab.dispose();
  }
}

async function renderCompareQuad(browser, refUri, curBase64, outPath) {
  const tab = await openTab(browser, 1600, 1000);
  try {
    const curUri = `data:image/png;base64,${curBase64}`;
    await tab.send("Page.navigate", { url: "about:blank" });
    await sleep(60);
    const metrics = await evalInTab(
      tab,
      async (rSrc, cSrc) => {
        const load = (src) =>
          new Promise((ok, fail) => {
            const im = new Image();
            im.onload = () => ok(im);
            im.onerror = fail;
            im.src = src;
          });
        const [rImg, cImg] = await Promise.all([load(rSrc), load(cSrc)]);
        const w = cImg.naturalWidth;
        const h = cImg.naturalHeight;
        const mk = () => { const cv = document.createElement("canvas"); cv.width = w; cv.height = h; return cv; };
        const rc = mk(), cc = mk(), oc = mk(), dc = mk();
        const rCtx = rc.getContext("2d"), cCtx = cc.getContext("2d"), oCtx = oc.getContext("2d"), dCtx = dc.getContext("2d");
        rCtx.drawImage(rImg, 0, 0, w, h);
        cCtx.drawImage(cImg, 0, 0, w, h);
        oCtx.globalAlpha = 0.5;
        oCtx.drawImage(rImg, 0, 0, w, h);
        oCtx.drawImage(cImg, 0, 0, w, h);

        const rd = rCtx.getImageData(0, 0, w, h).data;
        const cd = cCtx.getImageData(0, 0, w, h).data;
        const hd = dCtx.createImageData(w, h);
        let changed = 0;
        const gridChanged = Array(9).fill(0);
        const gridTotal = Array(9).fill(0);

        for (let y = 0; y < h; y++) {
          const gy = Math.min(2, Math.floor((y * 3) / h));
          for (let x = 0; x < w; x++) {
            const gx = Math.min(2, Math.floor((x * 3) / w));
            const cell = gy * 3 + gx;
            gridTotal[cell]++;
            const i = (y * w + x) * 4;
            const delta = (Math.abs(rd[i] - cd[i]) + Math.abs(rd[i + 1] - cd[i + 1]) + Math.abs(rd[i + 2] - cd[i + 2])) / 3;
            if (delta > 16) {
              changed++;
              gridChanged[cell]++;
              const boost = Math.min(255, Math.round(delta * 2.2));
              hd.data[i] = 255;
              hd.data[i + 1] = Math.max(0, 180 - boost);
              hd.data[i + 2] = 40;
              hd.data[i + 3] = 235;
            } else {
              hd.data[i] = Math.round(cd[i] * 0.25);
              hd.data[i + 1] = Math.round(cd[i + 1] * 0.25);
              hd.data[i + 2] = Math.round(cd[i + 2] * 0.25);
              hd.data[i + 3] = 255;
            }
          }
        }
        dCtx.putImageData(hd, 0, 0);

        document.body.style.cssText = "margin:0;padding:16px;background:#111318;color:#eef0f4;font:13px -apple-system,sans-serif;";
        const grid = document.createElement("div");
        grid.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:14px;";
        for (const [title, cv] of [
          [`1. Reference (${rImg.naturalWidth}x${rImg.naturalHeight})`, rc],
          [`2. Current Build (${w}x${h})`, cc],
          ["3. 50/50 Alignment Blend", oc],
          [`4. Diff Heatmap (${((changed / (w * h)) * 100).toFixed(2)}% pixels > 16 delta)`, dc],
        ]) {
          const fig = document.createElement("figure");
          fig.style.cssText = "margin:0;background:#1a1d24;border:1px solid #2b303c;";
          const cap = document.createElement("figcaption");
          cap.style.cssText = "padding:6px 10px;font-weight:600;";
          cap.textContent = title;
          cv.style.cssText = "display:block;width:100%;height:auto;";
          fig.append(cap, cv);
          grid.appendChild(fig);
        }
        document.body.replaceChildren(grid);

        const labels = [
          "top-left", "top-center", "top-right",
          "mid-left", "mid-center", "mid-right",
          "bottom-left", "bottom-center", "bottom-right",
        ];
        const regions = {};
        for (let i = 0; i < 9; i++) {
          regions[labels[i]] = Number(((gridChanged[i] / Math.max(1, gridTotal[i])) * 100).toFixed(2));
        }
        return {
          overall_diff_pct: Number(((changed / (w * h)) * 100).toFixed(2)),
          reference_size: [rImg.naturalWidth, rImg.naturalHeight],
          current_size: [w, h],
          aspect_drift_pct: Number(
            (Math.abs(rImg.naturalWidth / rImg.naturalHeight - w / h) / (rImg.naturalWidth / rImg.naturalHeight) * 100).toFixed(2)
          ),
          nine_grid_diff_pct: regions,
          doc_w: Math.ceil(document.documentElement.scrollWidth),
          doc_h: Math.ceil(document.documentElement.scrollHeight),
        };
      },
      refUri,
      curUri
    );
    await tab.send("Emulation.setDeviceMetricsOverride", {
      width: Math.min(2400, metrics.doc_w),
      height: metrics.doc_h,
      deviceScaleFactor: 1,
      mobile: false,
    });
    const { data } = await tab.send("Page.captureScreenshot", { format: "png" });
    writeFileSync(outPath, Buffer.from(data, "base64"));
    delete metrics.doc_w;
    delete metrics.doc_h;
    return { compare_file: outPath, ...metrics };
  } finally {
    await tab.dispose();
  }
}

function parseArgs(argv) {
  const opts = {
    targets: [], sizes: ["desktop"], out: "shots", steps: [],
    compare: null, stitches: [], columns: 2, root: null, json: false,
  };
  let explicitSize = false;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--size") {
      const vals = argv[++i].split(",").map((s) => s.trim()).filter(Boolean);
      if (!explicitSize) { opts.sizes = vals; explicitSize = true; }
      else opts.sizes.push(...vals);
    } else if (a === "--out") opts.out = argv[++i];
    else if (a === "--steps") opts.steps.push(argv[++i]);
    else if (a === "--compare") opts.compare = argv[++i];
    else if (a === "--stitch") opts.stitches.push({ path: argv[++i], label: "" });
    else if (a === "--label" && opts.stitches.length) opts.stitches[opts.stitches.length - 1].label = argv[++i];
    else if (a === "--columns") opts.columns = Number(argv[++i]) || 1;
    else if (a === "--root") opts.root = argv[++i];
    else if (a === "--json") opts.json = true;
    else if (a === "--help" || a === "-h") { opts.help = true; return opts; }
    else if (!a.startsWith("-")) opts.targets.push(a);
    else throw new Error(`Unknown option: ${a}`);
  }
  return opts;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help || (!opts.targets.length && !opts.stitches.length)) {
    console.log(
      "Usage:\n" +
      "  node scripts/visual_capture_compare.mjs <page.html|url> [--size desktop,mobile,1440x900:full] [--steps \"click .btn; wait 200\"] [--compare ref.png] [--out ./shots] [--json]\n" +
      "  node scripts/visual_capture_compare.mjs --stitch m1.png [--label Hero] --stitch m2.png --columns 1 --out ./shots"
    );
    process.exit(opts.help ? 0 : 2);
  }

  const outDir = resolve(opts.out);
  mkdirSync(outDir, { recursive: true });
  const browser = await launchBrowser();
  let server = null;

  try {
    if (opts.stitches.length) {
      const stitchOut = join(outDir, "stitch.png");
      const summary = await renderStitchImage(browser, opts.stitches, opts.columns, stitchOut);
      writeFileSync(join(outDir, "report.json"), JSON.stringify([summary], null, 2));
      console.log(JSON.stringify(summary, null, 2));
      return;
    }

    const target = opts.targets[0];
    let targetUrl = target;
    if (!/^https?:\/\//i.test(target)) {
      const absFile = resolve(target);
      if (!existsSync(absFile)) throw new Error(`Target file not found: ${target}`);
      const serveRoot = opts.root ? resolve(opts.root) : dirname(absFile);
      server = await startLocalStaticServer(serveRoot);
      const rel = absFile.slice(serveRoot.length).replace(/\\/g, "/").replace(/^\/+/, "");
      targetUrl = `${server.baseUrl}/${rel}`;
    }

    const refUri = opts.compare ? toDataUri(opts.compare) : null;
    const reports = [];

    for (const rawSize of opts.sizes) {
      const spec = parseSizeSpec(rawSize);
      const tab = await openTab(browser, spec.width, spec.height);
      try {
        tab.loaded = false;
        await tab.send("Page.navigate", { url: targetUrl });
        for (let i = 0; i < 150 && !tab.loaded; i++) await sleep(100);
        await evalInTab(tab, () => (document.fonts ? document.fonts.ready : Promise.resolve()));
        await sleep(250);
        for (const st of opts.steps) await runSteps(tab, st);

        const lint = await evalInTab(tab, lintRenderedDom);
        if (spec.full) {
          const fullH = await evalInTab(tab, () => Math.max(innerHeight, Math.ceil(document.documentElement.scrollHeight)));
          await tab.send("Emulation.setDeviceMetricsOverride", {
            width: spec.width, height: Math.min(16000, fullH), deviceScaleFactor: 1, mobile: spec.width < 600,
          });
          await sleep(100);
        }
        const { data } = await tab.send("Page.captureScreenshot", { format: "png" });
        const shotPath = join(outDir, `${spec.label}.png`);
        writeFileSync(shotPath, Buffer.from(data, "base64"));

        const entry = {
          size: spec.label,
          viewport: [spec.width, spec.height],
          file: shotPath,
          console_errors: tab.errors,
          lint,
        };
        if (refUri) {
          const cmpPath = join(outDir, `${spec.label}-compare.png`);
          entry.comparison = await renderCompareQuad(browser, refUri, data, cmpPath);
        }
        reports.push(entry);
      } finally {
        await tab.dispose();
      }
    }

    writeFileSync(join(outDir, "report.json"), JSON.stringify(reports, null, 2));
    console.log(JSON.stringify(reports, null, 2));
  } finally {
    if (server) await server.close();
    await browser.close();
  }
}

main().catch((err) => {
  console.error(`visual_capture_compare error: ${err?.message || err}`);
  process.exit(2);
});
