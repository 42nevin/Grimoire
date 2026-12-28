#!/usr/bin/env node
// Deterministic static motion scanner across CSS, SCSS, HTML <style>, CSS-in-JS template literals,
// Tailwind utilities, and JSX/Vue/Svelte components. Zero dependencies (Node.js 18+ stdlib only).
//
// Detects:
//   - transition-all (naming the exact properties changed across :hover/:focus/open states)
//   - layout-animation (animating width/height/top/left/margin/padding/grid-template-*)
//   - untransitioned-overlay (conditional Modal/Dialog/Drawer/Popover/Tooltip/Toast without motion)
//   - hover-without-transition (hover rules mutating visual properties without covering transition)
//   - slow-duration (> 1000ms literal or resolved through var(--token) chains)
//   - asymmetry-violation (overlay close duration > open duration, or bounce easing on exit)
//   - scale-too-deep (UI chrome pre-scale < 0.90) & large-surface-blur (blur > 4px on large containers)
//   - no-reduced-motion (project animates without @media (prefers-reduced-motion))
//   - inconsistent-durations (> 5 distinct off-scale literal durations across project)
//
// Usage:
//   node scripts/static_motion_scan.mjs [dir] [--json] [--min-score 80]

import { readdirSync, readFileSync, statSync } from "node:fs";
import { basename, extname, join, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const SCAN_EXTS = new Set([
  ".css", ".scss", ".less", ".html", ".jsx", ".tsx", ".js", ".mjs", ".ts", ".vue", ".svelte",
]);
const STYLESHEET_EXTS = new Set([".css", ".scss", ".less"]);
const MARKUP_EXTS = new Set([".html", ".vue", ".svelte"]);
const JSX_EXTS = new Set([".jsx", ".tsx", ".js", ".mjs", ".ts"]);
const IGNORE_DIRS = new Set([
  "node_modules", ".git", "dist", "build", "out", ".next", ".nuxt", ".output",
  "coverage", "vendor", ".cache", ".turbo", ".vercel", "storybook-static",
  "__fixtures__", "__tests__", "__mocks__", "__snapshots__",
]);

const STANDARD_SCALE_MS = new Set([40, 80, 100, 120, 140, 150, 160, 180, 200, 220, 240, 250, 300, 350, 400, 500]);
const SLOW_THRESHOLD_MS = 1000;

const LAYOUT_PROPS = new Set([
  "height", "width", "max-width", "min-width", "top", "left", "right", "bottom", "inset",
  "margin", "margin-top", "margin-bottom", "margin-left", "margin-right",
  "padding", "padding-top", "padding-bottom", "padding-left", "padding-right",
  "grid-template-columns", "font-size", "letter-spacing",
]);
const VISUAL_PROPS = new Set([
  "background", "background-color", "color", "border-color", "border", "box-shadow",
  "transform", "opacity", "filter", "outline-color", "fill", "stroke", "scale", "translate", "rotate",
]);

const OPEN_STATES = new Set([
  "open", "opened", "is-open", "active", "is-active", "visible", "is-visible",
  "show", "shown", "is-shown", "expanded", "is-expanded", "enter", "enter-active", "enter-to",
]);
const CLOSE_STATES = new Set([
  "closing", "is-closing", "leaving", "leave", "leave-active", "leave-to",
  "exit", "exiting", "exit-active", "hiding", "is-hiding", "closed", "is-closed",
]);

const COMPONENT_ROLES = [
  { role: "tooltip", re: /(?:^|[-_])(tooltip|tip)(?:$|[-_])/i, reversible: false, maxBlur: 2, minScale: 0.95 },
  { role: "dropdown", re: /(?:^|[-_])(dropdown|popover|menu|listbox|combobox)(?:$|[-_])/i, reversible: false, maxBlur: 3, minScale: 0.93 },
  { role: "modal", re: /(?:^|[-_])(modal|dialog|alertdialog)(?:$|[-_])/i, reversible: false, maxBlur: 3, minScale: 0.92 },
  { role: "drawer", re: /(?:^|[-_])(drawer|sheet|sidebar|panel)(?:$|[-_])/i, reversible: false, maxBlur: 3, minScale: 0.94 },
  { role: "toast", re: /(?:^|[-_])(toast|snackbar|banner)(?:$|[-_])/i, reversible: false, maxBlur: 3, minScale: 0.94 },
  { role: "tabs", re: /(?:^|[-_])(tab|tabs|tablist|segmented)(?:$|[-_])/i, reversible: true, maxBlur: 2, minScale: 0.95 },
  { role: "accordion", re: /(?:^|[-_])(accordion|disclosure|collapse|collapsible)(?:$|[-_])/i, reversible: true, maxBlur: 2, minScale: 0.95 },
];

function collectFiles(root) {
  const st = statSync(root);
  if (st.isFile()) {
    return [{ path: basename(root), ext: extname(root), content: readFileSync(root, "utf8") }];
  }
  const out = [];
  function walk(dir, depth) {
    if (depth > 12) return;
    let entries;
    try { entries = readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (e.name.startsWith(".") && e.name !== ".") continue;
      const full = join(dir, e.name);
      if (e.isDirectory()) {
        if (IGNORE_DIRS.has(e.name)) continue;
        if (e.name === "fixtures" && /^tests?$/i.test(basename(dir))) continue;
        walk(full, depth + 1);
        continue;
      }
      const ext = extname(e.name).toLowerCase();
      if (!SCAN_EXTS.has(ext)) continue;
      if (/\.min\.(js|css)$/i.test(e.name) || /\.d\.ts$/i.test(e.name) || /\.(test|spec)\./i.test(e.name)) continue;
      let fstat;
      try { fstat = statSync(full); } catch { continue; }
      if (fstat.size > 400_000) continue;
      try {
        out.push({ path: relative(root, full).replace(/\\/g, "/"), ext, content: readFileSync(full, "utf8") });
      } catch {}
    }
  }
  walk(root, 0);
  return out;
}

function buildLineIndex(content) {
  const starts = [0];
  for (let i = 0; i < content.length; i++) if (content[i] === "\n") starts.push(i + 1);
  return (offset) => {
    let lo = 0;
    let hi = starts.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (starts[mid] <= offset) lo = mid;
      else hi = mid - 1;
    }
    return lo + 1;
  };
}

function extractTemplateLiterals(src) {
  const out = [];
  let mode = null;
  let start = 0;
  let depth = 0;
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (mode === null) {
      if (c === "`") { mode = "`"; start = i + 1; depth = 0; }
      else if (c === "'" || c === '"') mode = c;
      else if (c === "/" && src[i + 1] === "/") mode = "line";
      else if (c === "/" && src[i + 1] === "*") { mode = "block"; i++; }
    } else if (mode === "`") {
      if (c === "\\") i++;
      else if (c === "$" && src[i + 1] === "{") { depth++; i++; }
      else if (c === "}" && depth > 0) depth--;
      else if (c === "`" && depth === 0) { out.push({ start, text: src.slice(start, i) }); mode = null; }
    } else if (mode === "'" || mode === '"') {
      if (c === "\\") i++;
      else if (c === mode || c === "\n") mode = null;
    } else if (mode === "line" && c === "\n") mode = null;
    else if (mode === "block" && c === "*" && src[i + 1] === "/") { mode = null; i++; }
  }
  return out;
}

function blankInterpolations(text) {
  let out = "";
  let depth = 0;
  for (let i = 0; i < text.length; i++) {
    if (depth === 0 && text[i] === "$" && text[i + 1] === "{") {
      depth = 1;
      out += "  ";
      i++;
      continue;
    }
    if (depth > 0) {
      if (text[i] === "{") depth++;
      else if (text[i] === "}") depth--;
      out += text[i] === "\n" ? "\n" : " ";
      continue;
    }
    out += text[i];
  }
  return out;
}

function extractCssBlocks(file) {
  if (STYLESHEET_EXTS.has(file.ext)) return [{ text: file.content, offset: 0 }];
  const blocks = [];
  if (MARKUP_EXTS.has(file.ext) || JSX_EXTS.has(file.ext)) {
    const styleRe = /<style\b[^>]*>([\s\S]*?)<\/style>/gi;
    let m;
    while ((m = styleRe.exec(file.content))) {
      blocks.push({ text: m[1], offset: m.index + m[0].indexOf(m[1]) });
    }
    for (const tpl of extractTemplateLiterals(file.content)) {
      if (!/[{;]/.test(tpl.text)) continue;
      if (!/(transition|animation|transform|opacity|@keyframes)\s*[:{\s]/.test(tpl.text)) continue;
      blocks.push({ text: blankInterpolations(tpl.text), offset: tpl.start });
    }
  }
  return blocks;
}

function splitTopLevel(s, sep = ",") {
  const out = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === "(" || c === "[") depth++;
    else if (c === ")" || c === "]") depth = Math.max(0, depth - 1);
    else if (c === sep && depth === 0) {
      const part = s.slice(start, i).trim();
      if (part) out.push(part);
      start = i + 1;
    }
  }
  const tail = s.slice(start).trim();
  if (tail) out.push(tail);
  return out;
}

function nestSelector(parent, child) {
  const ps = splitTopLevel(parent);
  const cs = splitTopLevel(child);
  const out = [];
  for (const p of ps) for (const ch of cs) out.push(ch.includes("&") ? ch.replace(/&/g, p) : `${p} ${ch}`);
  return out.join(", ");
}

function parseCss(src) {
  const text = src.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
  const rules = [];
  const keyframes = [];
  const stack = [];
  let seg = 0;

  const parentRule = () => {
    for (let k = stack.length - 1; k >= 0; k--) if (stack[k].type === "rule") return stack[k];
    return null;
  };
  const mediaStack = () => stack.filter((s) => s.type === "at").map((s) => s.prelude);
  const inKeyframes = () => stack.some((s) => s.type === "keyframes");

  const addDecl = (node, raw, at) => {
    if (!node || !raw.trim()) return;
    const m = raw.match(/^\s*(--[A-Za-z0-9_-]+|-?[A-Za-z][A-Za-z-]*)\s*:([\s\S]*)$/);
    if (!m) return;
    let value = m[2].trim();
    const important = /!\s*important\s*$/i.test(value);
    if (important) value = value.replace(/!\s*important\s*$/i, "").trim();
    const lead = raw.length - raw.trimStart().length;
    (node.decls = node.decls || []).push({ prop: m[1].toLowerCase(), value, important, index: at + lead });
  };

  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '"' || c === "'") {
      const q = c;
      for (i++; i < text.length && text[i] !== q && text[i] !== "\n"; i++) if (text[i] === "\\") i++;
      continue;
    }
    if (c === "{") {
      const raw = text.slice(seg, i);
      const prelude = raw.trim().replace(/\s+/g, " ");
      const index = seg + (raw.length - raw.trimStart().length);
      let node;
      if (/^@(-webkit-)?keyframes\b/i.test(prelude)) {
        node = { type: "keyframes", name: prelude.split(/\s+/)[1] || "", frames: [], index };
      } else if (inKeyframes()) {
        node = { type: "frame", prelude, decls: [], index };
      } else if (prelude.startsWith("@")) {
        const kind = /^@(media|supports|layer|container|starting-style|scope)\b/i.test(prelude) ? "at" : "other";
        node = { type: kind, prelude, decls: [], index };
      } else {
        const p = parentRule();
        node = { type: "rule", selector: p ? nestSelector(p.selector, prelude) : prelude, decls: [], media: mediaStack(), index };
      }
      stack.push(node);
      seg = i + 1;
    } else if (c === ";") {
      addDecl(stack[stack.length - 1], text.slice(seg, i), seg);
      seg = i + 1;
    } else if (c === "}") {
      addDecl(stack[stack.length - 1], text.slice(seg, i), seg);
      seg = i + 1;
      const node = stack.pop();
      if (!node) continue;
      if (node.type === "rule") rules.push(node);
      else if (node.type === "keyframes") keyframes.push(node);
      else if (node.type === "frame") {
        const kf = stack[stack.length - 1];
        if (kf && kf.type === "keyframes") kf.frames.push(node);
      } else if (node.type === "at" && node.decls && node.decls.length) {
        const p = parentRule();
        if (p) rules.push({ type: "rule", selector: p.selector, decls: node.decls, media: [...mediaStack(), node.prelude], index: node.index });
      }
    }
  }
  return { rules, keyframes };
}

function toMs(num, unit) {
  return unit.toLowerCase() === "s" ? parseFloat(num) * 1000 : parseFloat(num);
}

function resolveVars(value, props, depth = 0) {
  let via = null;
  if (depth > 8 || !value.includes("var(")) return { value, via };
  let out = "";
  for (let i = 0; i < value.length; i++) {
    if (value.startsWith("var(", i)) {
      let d = 0;
      let j = i + 3;
      for (; j < value.length; j++) {
        if (value[j] === "(") d++;
        else if (value[j] === ")") { d--; if (d === 0) break; }
      }
      const inner = value.slice(i + 4, j);
      const parts = splitTopLevel(inner);
      const name = (parts[0] || "").trim();
      const fallback = inner.includes(",") ? inner.slice(inner.indexOf(",") + 1).trim() : "";
      const def = props.get(name);
      if (def) {
        const r = resolveVars(def.value, props, depth + 1);
        out += r.value;
        if (!via) via = { name, path: def.path, line: def.line };
      } else if (fallback) {
        out += resolveVars(fallback, props, depth + 1).value;
      } else {
        out += `var(${inner})`;
      }
      i = j;
      continue;
    }
    out += value[i];
  }
  return { value: out, via };
}

const EASING_RE = /\b(linear|ease-in-out|ease-in|ease-out|ease|step-start|step-end)\b|cubic-bezier\([^)]*\)|steps\([^)]*\)|linear\([^)]*\)/i;

function parseTransitionItems(value) {
  if (!value || /^\s*none\s*$/i.test(value)) return [];
  const items = [];
  for (const part of splitTopLevel(value)) {
    if (/^\s*none\s*$/i.test(part)) continue;
    const times = [...part.matchAll(/(-?\d*\.?\d+)(ms|s)\b/gi)].map((m) => toMs(m[1], m[2]));
    const easeM = part.match(EASING_RE);
    const cleaned = part.replace(EASING_RE, " ").replace(/(-?\d*\.?\d+)(ms|s)\b/gi, " ").trim();
    const prop = (
      cleaned.split(/\s+/).find((w) => /^[a-z-]+$/i.test(w) && !/^(normal|allow-discrete)$/i.test(w)) || "all"
    ).toLowerCase();
    items.push({ prop, ms: times[0] ?? 0, delay: times[1] ?? 0, ease: easeM ? easeM[0] : "ease" });
  }
  return items;
}

function stripStateSelector(sel) {
  return sel
    .replace(/:(hover|focus|focus-visible|focus-within|active)\b/gi, "")
    .replace(/\[(?:data-state|data-open|aria-expanded|open)[^\]]*\]/gi, "")
    .replace(/\.(?:is-open|open|opened|is-closing|closing|active|is-active|leaving|exiting)\b/gi, "")
    .trim();
}

function classifySelectorState(sel, media) {
  if (media.some((m) => /@starting-style/i.test(m))) return "starting";
  if (/:hover\b/i.test(sel)) return "hover";
  for (const cls of sel.matchAll(/\.([A-Za-z0-9_-]+)/g)) {
    if (CLOSE_STATES.has(cls[1].toLowerCase())) return "closing";
    if (OPEN_STATES.has(cls[1].toLowerCase())) return "open";
  }
  if (/data-state=["']?(closed|hidden)/i.test(sel) || /data-(closing|exiting|ending-style)/i.test(sel)) return "closing";
  if (/data-state=["']?(open|visible|active)/i.test(sel) || /aria-expanded=["']?true/i.test(sel) || /\[open\]/i.test(sel)) return "open";
  return "base";
}

function detectComponentRole(sel) {
  for (const spec of COMPONENT_ROLES) {
    if (spec.re.test(sel)) return spec;
  }
  return null;
}

function hasOvershootBezier(ease) {
  const m = ease.match(/cubic-bezier\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\)/i);
  if (!m) return false;
  return parseFloat(m[2]) > 1.05 || parseFloat(m[4]) > 1.05;
}

export function scanProject(rootPath) {
  const files = collectFiles(rootPath);
  const parsedBlocks = [];
  let hasAnyMotion = false;
  let hasReducedMotionGuard = false;

  for (const f of files) {
    if (/prefers-reduced-motion/i.test(f.content)) hasReducedMotionGuard = true;
    const lineOf = buildLineIndex(f.content);
    for (const block of extractCssBlocks(f)) {
      const parsed = parseCss(block.text);
      parsedBlocks.push({
        path: f.path,
        ext: f.ext,
        rules: parsed.rules,
        keyframes: parsed.keyframes,
        lineOf: (idx) => lineOf(idx + block.offset),
      });
    }
  }

  // Collect custom properties outside reduced-motion blocks.
  const customProps = new Map();
  for (const pb of parsedBlocks) {
    for (const r of pb.rules) {
      if (r.media.some((m) => /prefers-reduced-motion/i.test(m))) continue;
      for (const d of r.decls) {
        if (d.prop.startsWith("--") && !customProps.has(d.prop)) {
          customProps.set(d.prop, { value: d.value, path: pb.path, line: pb.lineOf(d.index) });
        }
      }
    }
  }

  const findings = [];
  const addFinding = (rule, severity, path, line, message) => {
    const key = `${rule}|${path}:${line}|${message}`;
    if (!addFinding.seen.has(key)) {
      addFinding.seen.add(key);
      findings.push({ rule, severity, path, line, message });
    }
  };
  addFinding.seen = new Set();

  // Map base selector -> changed visual/layout props across state rules & transition coverage.
  const baseStates = new Map();
  const observedDurations = [];

  for (const pb of parsedBlocks) {
    for (const r of pb.rules) {
      const inReduced = r.media.some((m) => /prefers-reduced-motion/i.test(m));
      if (inReduced) {
        // Check reduced-motion traps: `0.01ms !important` blanket wipe or `scale: 1` implicit transition leak.
        for (const d of r.decls) {
          if ((d.prop === "animation-duration" || d.prop === "transition-duration") && /0\.01ms/i.test(d.value)) {
            addFinding(
              "reduced-motion-blanket-wipe",
              "minor",
              pb.path,
              pb.lineOf(d.index),
              "Blanket 0.01ms duration strips gentle opacity crossfades and still snaps spatial transforms; zero out translate/scale while keeping <=150ms opacity transitions."
            );
          }
          if (d.prop === "scale" && d.value.trim() === "1" && /:active\b/i.test(r.selector)) {
            addFinding(
              "reduced-motion-scale-leak",
              "warn",
              pb.path,
              pb.lineOf(d.index),
              "Setting `:active { scale: 1 }` under prefers-reduced-motion still triggers a `none -> 1` scale transition in Chromium; use `scale: none; transform: none;`."
            );
          }
        }
        continue;
      }

      const state = classifySelectorState(r.selector, r.media);
      const baseSel = `${pb.path}::${stripStateSelector(r.selector)}`;
      if (!baseStates.has(baseSel)) {
        baseStates.set(baseSel, {
          path: pb.path,
          selector: stripStateSelector(r.selector),
          role: detectComponentRole(r.selector),
          baseTransitions: [],
          stateChangedProps: new Set(),
          hoverRule: null,
          openTimings: [],
          closeTimings: [],
          closeEasings: [],
          transitionAllDecls: [],
        });
      }
      const entry = baseStates.get(baseSel);

      for (const d of r.decls) {
        if (d.prop === "transition" || d.prop === "transition-property" || d.prop === "transition-duration") {
          hasAnyMotion = true;
          const resolved = resolveVars(d.value, customProps);
          const items = d.prop === "transition" ? parseTransitionItems(resolved.value) : [];
          if (d.prop === "transition") {
            if (state === "base" || state === "open") entry.baseTransitions.push(...items);
            if (state === "open") items.forEach((it) => it.ms > 0 && entry.openTimings.push(it.ms));
            if (state === "closing") {
              items.forEach((it) => {
                if (it.ms > 0) entry.closeTimings.push(it.ms);
                if (it.ease) entry.closeEasings.push({ ease: it.ease, line: pb.lineOf(d.index) });
              });
            }
          }
          if ((d.prop === "transition" && items.some((it) => it.prop === "all")) || (d.prop === "transition-property" && /\ball\b/i.test(resolved.value))) {
            entry.transitionAllDecls.push({ line: pb.lineOf(d.index) });
          }
          for (const it of items) {
            if (it.ms > 20) observedDurations.push(it.ms);
            if (it.ms > SLOW_THRESHOLD_MS) {
              const secs = (it.ms / 1000).toFixed(2).replace(/\.?0+$/, "");
              addFinding(
                "slow-duration",
                "warn",
                pb.path,
                pb.lineOf(d.index),
                resolved.via
                  ? `Transition runs ${secs}s via ${resolved.via.name} (${resolved.via.path}:${resolved.via.line}); keep UI transitions well under 1s.`
                  : `Transition runs ${secs}s; keep UI chrome transitions well under 1s (typically 100-400ms).`
              );
            }
            if (LAYOUT_PROPS.has(it.prop) && (it.ms > 0 || !/\d/.test(d.value))) {
              addFinding(
                "layout-animation",
                "warn",
                pb.path,
                pb.lineOf(d.index),
                `Transitioning layout property '${it.prop}' triggers per-frame reflow; use transform, opacity, clip-path, or grid-template-rows: 0fr -> 1fr with inner wrapper padding.`
              );
            }
          }
        } else if (d.prop === "animation" || d.prop === "animation-name") {
          hasAnyMotion = true;
        } else {
          if ( state !== "base" && (VISUAL_PROPS.has(d.prop) || LAYOUT_PROPS.has(d.prop)) ) {
            entry.stateChangedProps.add(d.prop);
          }
          if (state === "hover" && VISUAL_PROPS.has(d.prop)) {
            entry.hoverRule = entry.hoverRule || { line: pb.lineOf(d.index), props: new Set() };
            entry.hoverRule.props.add(d.prop);
          }
          // Check extreme pre-scale (< 0.90) on UI chrome overlays.
          if ((d.prop === "transform" || d.prop === "scale") && entry.role) {
            const sm = d.value.match(/scale(?:3d)?\(\s*(-?\d*\.?\d+)/i) || (d.prop === "scale" ? d.value.match(/^(-?\d*\.?\d+)/) : null);
            if (sm) {
              const sc = parseFloat(sm[1]);
              if (sc >= 0 && sc < 0.9) {
                addFinding(
                  "scale-too-deep",
                  "warn",
                  pb.path,
                  pb.lineOf(d.index),
                  `${entry.role.role} starts from scale(${sc}); start anchored/modal overlays from 0.93-0.98 so they do not Collapse or zoom theatrically.`
                );
              }
            }
          }
          // Check large-surface animated blur (> 4px) or backdrop-filter transition.
          if ((d.prop === "filter" || d.prop === "backdrop-filter") && entry.role && ["modal", "drawer"].includes(entry.role.role)) {
            const bm = d.value.match(/blur\(\s*(\d*\.?\d+)px/i);
            if (bm && parseFloat(bm[1]) > 4) {
              addFinding(
                "large-surface-blur",
                "warn",
                pb.path,
                pb.lineOf(d.index),
                `Animating ${d.prop}: blur(${bm[1]}px) on a ${entry.role.role} causes costly GPU rasterization; reserve <=3px transient blur for small inline swaps.`
              );
            }
          }
        }
      }
    }

    for (const kf of pb.keyframes) {
      hasAnyMotion = true;
      for (const fr of kf.frames) {
        for (const d of fr.decls) {
          if (LAYOUT_PROPS.has(d.prop)) {
            addFinding(
              "layout-animation",
              "warn",
              pb.path,
              pb.lineOf(d.index),
              `@keyframes '${kf.name}' animates layout property '${d.prop}'; animate transform/opacity/clip-path on the compositor instead.`
            );
          }
        }
      }
    }
  }

  for (const entry of baseStates.values()) {
    const changed = [...entry.stateChangedProps];
    for (const ta of entry.transitionAllDecls) {
      const hint = changed.length
        ? `Replace 'transition: all' with the exact properties changed across states: ${changed.join(", ")}.`
        : "Replace 'transition: all' with explicit compositor properties (e.g. transform, opacity, background-color).";
      addFinding("transition-all", "warn", entry.path, ta.line, hint);
    }

    if (entry.hoverRule && entry.baseTransitions.length > 0) {
      const covered = new Set(entry.baseTransitions.map((t) => t.prop));
      if (!covered.has("all")) {
        const uncovered = [...entry.hoverRule.props].filter((p) => !covered.has(p) && !(p === "background-color" && covered.has("background")));
        if (uncovered.length) {
          addFinding(
            "hover-without-transition",
            "minor",
            entry.path,
            entry.hoverRule.line,
            `:hover mutates ${uncovered.join(", ")} without matching base transition property coverage.`
          );
        }
      }
    }

    if (entry.role && !entry.role.reversible && entry.openTimings.length && entry.closeTimings.length) {
      const openMax = Math.max(...entry.openTimings);
      const closeMax = Math.max(...entry.closeTimings);
      if (closeMax > openMax) {
        addFinding(
          "asymmetry-violation",
          "warn",
          entry.path,
          entry.closeEasings[0]?.line || 1,
          `${entry.role.role} exit (${closeMax}ms) is slower than enter (${openMax}ms); dismissals should be ~30-40% faster than entrances.`
        );
      }
    }

    for (const ce of entry.closeEasings) {
      if (hasOvershootBezier(ce.ease)) {
        addFinding(
          "bounce-on-exit",
          "warn",
          entry.path,
          ce.line,
          `Exit uses overshoot curve ${ce.ease}; reserve overshoot curves strictly for entrances or hover-out settles.`
        );
      }
    }
  }

  // Tailwind utility & conditional JSX/Vue/Svelte overlay checks.
  for (const f of files) {
    const lineOf = buildLineIndex(f.content);
    for (const m of f.content.matchAll(/\btransition-all\b/g)) {
      hasAnyMotion = true;
      addFinding(
        "transition-all",
        "warn",
        f.path,
        lineOf(m.index),
        "Tailwind 'transition-all' animates layout geometry alongside colors/transforms; prefer transition-transform, transition-opacity, or transition-colors."
      );
    }
    if (JSX_EXTS.has(f.ext) || MARKUP_EXTS.has(f.ext)) {
      const ov = f.content.match(/<(Modal|Dialog|Drawer|Sheet|Popover|Tooltip|Toast|Snackbar|Dropdown|DropdownMenu)\b/);
      const cond = /\{\s*\w[\w.]*\s*&&\s*</.test(f.content) || /\b(?:isOpen|open|visible)\s*[=?]/.test(f.content);
      const anim = /(AnimatePresence|motion\.|transition|@keyframes|@starting-style|data-state|data-\[state|duration-)/i.test(f.content);
      if (ov && cond && !anim) {
        addFinding(
          "untransitioned-overlay",
          "major",
          f.path,
          lineOf(ov.index),
          `Conditional <${ov[1]}> unmounts immediately with no enter/exit transition; keep mounted during exit or use @starting-style / transitionend.`
        );
      }
    }
  }

  if (hasAnyMotion && !hasReducedMotionGuard) {
    addFinding(
      "no-reduced-motion",
      "warn",
      "(project)",
      0,
      "Project defines CSS animations/transitions without any @media (prefers-reduced-motion: reduce) guard."
    );
  }

  const offScaleUnique = [...new Set(observedDurations.map((d) => Math.round(d)))].filter(
    (d) => !STANDARD_SCALE_MS.has(d)
  );
  if (offScaleUnique.length > 5) {
    addFinding(
      "inconsistent-durations",
      "info",
      "(project)",
      0,
      `${offScaleUnique.length} ad-hoc off-scale durations found (${offScaleUnique.sort((a, b) => a - b).slice(0, 8).map((v) => `${v}ms`).join(", ")}); consolidate onto semantic duration tokens.`
    );
  }

  const weights = { major: 10, warn: 4, minor: 2, info: 1 };
  const caps = {
    "untransitioned-overlay": 30,
    "transition-all": 16,
    "layout-animation": 16,
    "slow-duration": 16,
    "asymmetry-violation": 12,
    "no-reduced-motion": 12,
  };
  const perRule = {};
  for (const f of findings) {
    perRule[f.rule] = (perRule[f.rule] || 0) + (weights[f.severity] || 1);
  }
  let penalty = 0;
  for (const [rule, raw] of Object.entries(perRule)) {
    penalty += Math.min(raw, caps[rule] ?? raw);
  }
  const score = Math.max(0, 100 - penalty);

  return {
    score,
    scanned_files: files.length,
    findings_count: findings.length,
    findings,
  };
}

function main(argv) {
  let target = ".";
  let jsonOut = false;
  let minScore = 0;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--json") jsonOut = true;
    else if (a === "--min-score") minScore = Number(argv[++i] || 0);
    else if (a === "--help" || a === "-h") {
      console.log("Usage: node scripts/static_motion_scan.mjs [dir-or-file] [--json] [--min-score 0..100]");
      return 0;
    } else if (!a.startsWith("-")) target = a;
    else {
      console.error(`Unknown flag: ${a}`);
      return 2;
    }
  }

  const result = scanProject(resolve(target));
  if (jsonOut) {
    console.log(JSON.stringify(result, null, 2));
  } else {
    console.log(`Static Motion Scan: score=${result.score}/100 (files=${result.scanned_files}, findings=${result.findings_count})`);
    for (const f of result.findings) {
      const loc = f.line > 0 ? `${f.path}:${f.line}` : f.path;
      console.log(`  [${f.severity.toUpperCase()}] ${f.rule} @ ${loc} — ${f.message}`);
    }
  }
  return result.score < minScore ? 1 : 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  try {
    process.exit(main(process.argv.slice(2)));
  } catch (err) {
    console.error(`static_motion_scan error: ${err?.message || err}`);
    process.exit(2);
  }
}
