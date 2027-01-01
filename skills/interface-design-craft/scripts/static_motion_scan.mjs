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
//   - scale-from-zero (literal scale(0) entry/exit in rules or @keyframes)
//   - scale-too-deep (UI chrome pre-scale < 0.90) & large-surface-blur (blur > 4px on large containers)
//   - no-reduced-motion (project animates without @media (prefers-reduced-motion: reduce))
//   - reduced-motion-scale-leak (scale: 1 / transform: scale(1) inside prefers-reduced-motion: reduce)
//   - reduced-motion-blanket-wipe (near-zero <=1ms duration wipe inside prefers-reduced-motion: reduce)
//   - no-scannable-files (empty/unscannable target fails closed as unavailable coverage)
//   - inconsistent-durations (> 5 distinct off-scale literal durations across project)
//
// Usage:
//   node scripts/static_motion_scan.mjs [dir] [--json] [--min-score 80] [--strict]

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

function isScannableFile(name, size) {
  const ext = extname(name).toLowerCase();
  if (!SCAN_EXTS.has(ext)) return null;
  if (/\.min\.(js|css)$/i.test(name) || /\.d\.ts$/i.test(name) || /\.(test|spec)\./i.test(name)) return null;
  if (size > 400_000) return null;
  return ext;
}

function collectFiles(root) {
  const st = statSync(root);
  if (st.isFile()) {
    const name = basename(root);
    const ext = isScannableFile(name, st.size);
    if (!ext) return [];
    return [{ path: name, ext, content: readFileSync(root, "utf8") }];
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
      let fstat;
      try { fstat = statSync(full); } catch { continue; }
      const ext = isScannableFile(e.name, fstat.size);
      if (!ext) continue;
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
        node = { type: "keyframes", name: prelude.split(/\s+/)[1] || "", frames: [], media: mediaStack(), index };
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

const STATE_PSEUDO_RE = /:(hover|focus-visible|focus-within|focus|active)(?![A-Za-z0-9_-])/gi;
const STATE_ATTR_RE = /\[(?:data-state|data-open|aria-expanded|open)[^\]]*\]/gi;
const STATE_CLASS_RE = /\.(?:is-open|is-closing|is-active|opened|open|closing|active|leaving|exiting)(?![A-Za-z0-9_-])/gi;

function stripStateSelector(sel) {
  return sel
    .replace(STATE_PSEUDO_RE, "")
    .replace(STATE_ATTR_RE, "")
    .replace(STATE_CLASS_RE, "")
    .trim();
}

function extractStateQualifiers(sel, media) {
  const quals = new Set();
  if ((media || []).some((m) => /@starting-style/i.test(m))) quals.add("@starting-style");
  for (const m of sel.matchAll(STATE_PSEUDO_RE)) quals.add(`:${m[1].toLowerCase()}`);
  for (const m of sel.matchAll(STATE_ATTR_RE)) {
    quals.add(m[0].toLowerCase().replace(/\s+/g, "").replace(/["']/g, ""));
  }
  for (const m of sel.matchAll(STATE_CLASS_RE)) quals.add(m[0].toLowerCase());
  return quals;
}

function isSubsetSet(sub, sup) {
  for (const item of sub) {
    if (!sup.has(item)) return false;
  }
  return true;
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

const MODE_NONE = 0;
const MODE_R = 1;
const MODE_N = 2;
const MODE_ALL = MODE_R | MODE_N;

function isReduceTargeted(may, must) {
  return may === MODE_R || must === MODE_R;
}

function negateScope(s) {
  const may = MODE_ALL & ~s.must;
  const must = MODE_ALL & ~s.may;
  return { may, must, hasR: isReduceTargeted(may, must) };
}

function andScope(a, b) {
  const may = a.may & b.may;
  const must = a.must & b.must;
  if (may === MODE_NONE) return { may: MODE_NONE, must: MODE_NONE, hasR: false };
  const hasR =
    must === MODE_ALL
      ? false
      : isReduceTargeted(may, must) || (((may & MODE_R) !== 0) && (a.hasR || b.hasR));
  return { may, must, hasR };
}

function orScope(a, b) {
  const may = a.may | b.may;
  const must = a.must | b.must;
  if (may === MODE_NONE) return { may: MODE_NONE, must: MODE_NONE, hasR: false };
  if (must === MODE_ALL) return { may: MODE_ALL, must: MODE_ALL, hasR: false };
  const hasR = isReduceTargeted(may, must) || Boolean((may & MODE_R) && (a.hasR || b.hasR));
  return { may, must, hasR };
}

function tokenizeMediaTopLevel(expr) {
  const tokens = [];
  let i = 0;
  const n = expr.length;
  while (i < n) {
    while (i < n && /\s/.test(expr[i])) i++;
    if (i >= n) break;
    if (expr[i] === "(") {
      let depth = 0;
      const start = i;
      for (; i < n; i++) {
        if (expr[i] === "(") depth++;
        else if (expr[i] === ")") {
          depth--;
          if (depth === 0) { i++; break; }
        }
      }
      tokens.push({ type: "group", text: expr.slice(start, i) });
    } else {
      const start = i;
      while (i < n && !/[\s()]/.test(expr[i])) i++;
      tokens.push({ type: "word", text: expr.slice(start, i) });
    }
  }
  return tokens;
}

function evalMediaGroup(groupText) {
  const inner = groupText.slice(1, -1).trim();
  if (!inner) return { may: MODE_ALL, must: MODE_NONE, hasR: false };
  if (inner.includes("(")) return evalMediaBranch(inner);
  if (/^prefers-reduced-motion\s*:\s*reduce$/i.test(inner) || /^prefers-reduced-motion$/i.test(inner)) {
    return { may: MODE_R, must: MODE_R, hasR: true };
  }
  if (/^prefers-reduced-motion\s*:\s*no-preference$/i.test(inner)) {
    return { may: MODE_N, must: MODE_N, hasR: false };
  }
  return { may: MODE_ALL, must: MODE_NONE, hasR: false };
}

function evalMediaBranch(branchText) {
  const tokens = tokenizeMediaTopLevel(branchText.trim());
  if (!tokens.length) return { may: MODE_ALL, must: MODE_ALL, hasR: false };

  // Split top-level `or` clauses if present.
  const orClauses = [];
  let cur = [];
  for (const tok of tokens) {
    if (tok.type === "word" && tok.text.toLowerCase() === "or") {
      if (cur.length) orClauses.push(cur);
      cur = [];
    } else {
      cur.push(tok);
    }
  }
  if (cur.length) orClauses.push(cur);
  if (orClauses.length > 1) {
    let acc = { may: MODE_NONE, must: MODE_NONE, hasR: false };
    for (const clause of orClauses) {
      acc = orScope(acc, evalMediaConjunction(clause));
    }
    return acc;
  }
  return evalMediaConjunction(tokens);
}

function evalMediaConjunction(tokens) {
  if (!tokens.length) return { may: MODE_ALL, must: MODE_ALL, hasR: false };

  // CSS Media Queries leading `not`: negates either a single condition `not (...)` or the full query `not screen and (...)`.
  if (tokens[0].type === "word" && tokens[0].text.toLowerCase() === "not") {
    const rest = tokens.slice(1);
    if (!rest.length) return { may: MODE_ALL, must: MODE_NONE, hasR: false };
    // For `not <media-type> and <cond>` where <media-type> is `all` or non-preference device type,
    // evaluate the inner conjunction treating device media type cleanly.
    const inner = evalMediaConjunction(rest);
    return negateScope(inner);
  }

  let acc = { may: MODE_ALL, must: MODE_ALL, hasR: false };
  for (let i = 0; i < tokens.length; i++) {
    const tok = tokens[i];
    if (tok.type === "word") {
      const lw = tok.text.toLowerCase();
      if (lw === "and" || lw === "only" || lw === "all") continue;
      if (lw === "not" && i + 1 < tokens.length && tokens[i + 1].type === "group") {
        acc = andScope(acc, negateScope(evalMediaGroup(tokens[++i].text)));
      } else {
        // Non-preference media type (e.g. `screen`, `print`): true or false in either mode.
        acc = andScope(acc, { may: MODE_ALL, must: MODE_NONE, hasR: false });
      }
    } else if (tok.type === "group") {
      acc = andScope(acc, evalMediaGroup(tok.text));
    }
  }
  return acc;
}

function evalMediaQueryList(prelude) {
  if (!/^@media\b/i.test(prelude)) return { may: MODE_ALL, must: MODE_ALL, hasR: false };
  const body = prelude.replace(/^@media\b/i, "").trim();
  if (!body) return { may: MODE_ALL, must: MODE_ALL, hasR: false };
  const branches = splitTopLevel(body, ",");
  let acc = { may: MODE_NONE, must: MODE_NONE, hasR: false };
  for (const branch of branches) {
    if (!branch.trim()) continue;
    acc = orScope(acc, evalMediaBranch(branch));
  }
  return acc;
}

function evalMediaStack(mediaList) {
  let acc = { may: MODE_ALL, must: MODE_ALL, hasR: false };
  for (const prelude of mediaList || []) {
    if (!/^@media\b/i.test(prelude)) continue;
    acc = andScope(acc, evalMediaQueryList(prelude));
    if (acc.may === MODE_NONE) return { mask: MODE_NONE, targetsReduce: false };
  }
  return { mask: acc.may, targetsReduce: acc.hasR };
}

function computeSelectorSpecificity(selector) {
  let s = selector.replace(/:where\([^)]*\)/gi, "");
  s = s.replace(/:(?:is|not|has)\(([^)]*)\)/gi, " $1 ");
  const ids = (s.match(/#[A-Za-z0-9_-]+/g) || []).length;
  const noPseudoEls = s.replace(/::[A-Za-z0-9_-]+/g, " ");
  const pseudoEls = (s.match(/::[A-Za-z0-9_-]+/g) || []).length;
  const classes = (noPseudoEls.match(/\.[A-Za-z0-9_-]+/g) || []).length;
  const attrs = (noPseudoEls.match(/\[[^\]]+\]/g) || []).length;
  const pseudoClasses = (noPseudoEls.match(/:[A-Za-z][A-Za-z0-9_-]*/g) || []).length;
  const cleaned = noPseudoEls
    .replace(/#[A-Za-z0-9_-]+/g, " ")
    .replace(/\.[A-Za-z0-9_-]+/g, " ")
    .replace(/\[[^\]]+\]/g, " ")
    .replace(/:[A-Za-z][A-Za-z0-9_-]*(?:\([^)]*\))?/g, " ");
  const tags = (cleaned.match(/\b[A-Za-z][A-Za-z0-9_-]*\b/g) || []).length + pseudoEls;
  return [ids, classes + attrs + pseudoClasses, tags];
}

function compareTransitionWrites(a, b) {
  if (a.important !== b.important) return a.important ? 1 : -1;
  for (let i = 0; i < 3; i++) {
    if (a.specificity[i] !== b.specificity[i]) return a.specificity[i] - b.specificity[i];
  }
  if (a.offset !== b.offset) return a.offset - b.offset;
  return a.id - b.id;
}

function stripNonCssComments(text, ext) {
  let out = text.replace(/\/\*[\s\S]*?\*\//g, " ");
  if (MARKUP_EXTS.has(ext)) {
    out = out.replace(/<!--[\s\S]*?-->/g, " ");
  }
  if (JSX_EXTS.has(ext)) {
    out = out.replace(/(^|[^:\\])\/\/[^\n]*/g, "$1 ");
  }
  return out;
}

function isBlanketNearZeroWipeDuration(value) {
  const matches = [...value.matchAll(/(?<![A-Za-z0-9_.-])(\d*\.?\d+)(ms|s)\b/gi)];
  return matches.some((m) => {
    const ms = toMs(m[1], m[2]);
    return Number.isFinite(ms) && ms > 0 && ms <= 1;
  });
}

function isLiteralScaleZero(prop, value) {
  const trimmed = value.trim();
  if (prop === "scale") {
    return /^0(?:\.0+)?(?:\s+0(?:\.0+)?)*$/i.test(trimmed);
  }
  if (prop === "transform") {
    return /\bscale(?:3d)?\(\s*0(?:\.0+)?(?:\s*,\s*0(?:\.0+)?){0,2}\s*\)/i.test(trimmed);
  }
  return false;
}

function isReducedMotionScaleOne(prop, value) {
  const trimmed = value.trim();
  if (prop === "scale") {
    return /^1(?:\.0+)?(?:\s+1(?:\.0+)?)*$/i.test(trimmed);
  }
  if (prop === "transform") {
    return /\bscale(?:3d|x|y|z)?\(\s*1(?:\.0+)?(?:\s*,\s*1(?:\.0+)?){0,2}\s*\)/i.test(trimmed);
  }
  return false;
}

export function scanProject(rootPath) {
  const files = collectFiles(rootPath);
  if (files.length === 0) {
    const emptyFinding = {
      rule: "no-scannable-files",
      severity: "warn",
      path: "(target)",
      line: 0,
      message: "No scannable UI source files found; coverage is unavailable (do not treat empty target as clean).",
    };
    return {
      score: 0,
      coverage_available: false,
      scanned_files: 0,
      findings_count: 1,
      findings: [emptyFinding],
    };
  }
  const parsedBlocks = [];
  let hasReducedMotionExposure = false;
  let hasReduceMediaGuard = false;

  for (const f of files) {
    const uncommented = stripNonCssComments(f.content, f.ext);
    if (!STYLESHEET_EXTS.has(f.ext)) {
      if (/\bmotion-reduce:/i.test(uncommented) || /matchMedia\s*\(\s*["'`][^"'`]*prefers-reduced-motion\s*:\s*reduce/i.test(uncommented)) {
        hasReduceMediaGuard = true;
      }
    }
    const lineOf = buildLineIndex(f.content);
    for (const block of extractCssBlocks(f)) {
      const parsed = parseCss(block.text);
      const liveRules = [];
      for (const r of parsed.rules) {
        const scope = evalMediaStack(r.media);
        if (scope.mask === MODE_NONE) continue;
        if (scope.targetsReduce) hasReduceMediaGuard = true;
        liveRules.push({ ...r, scope });
      }
      const liveKeyframes = [];
      for (const kf of parsed.keyframes) {
        const scope = evalMediaStack(kf.media);
        if (scope.mask === MODE_NONE) continue;
        if (scope.targetsReduce) hasReduceMediaGuard = true;
        liveKeyframes.push({ ...kf, scope });
      }
      parsedBlocks.push({
        path: f.path,
        ext: f.ext,
        offset: block.offset,
        rules: liveRules,
        keyframes: liveKeyframes,
        lineOf: (idx) => lineOf(idx + block.offset),
      });
    }
  }

  // Collect default custom properties from rules active in no-preference mode (`mask & N`).
  const customProps = new Map();
  for (const pb of parsedBlocks) {
    for (const r of pb.rules) {
      if ((r.scope.mask & MODE_N) === 0) continue;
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

  // Unrelated hover/timing/asymmetry tracking keyed by (path, lane, strippedSel).
  const baseStates = new Map();
  // Per-(file, strippedSel) transition writes & state mutations for exact per-mode winning resolution.
  const transitionGroups = new Map();
  let nextDeclId = 1;
  const observedDurations = [];

  for (const pb of parsedBlocks) {
    for (const r of pb.rules) {
      const { mask, targetsReduce } = r.scope;
      if (targetsReduce) {
        // Check reduced-motion traps strictly on live R-targeted scopes (never bare exposure).
        for (const d of r.decls) {
          if ((d.prop === "animation-duration" || d.prop === "transition-duration") && isBlanketNearZeroWipeDuration(d.value)) {
            addFinding(
              "reduced-motion-blanket-wipe",
              "warn",
              pb.path,
              pb.lineOf(d.index),
              "Blanket near-zero (<=1ms) duration strips gentle opacity crossfades and still snaps spatial transforms; zero out translate/scale while keeping <=150ms opacity transitions."
            );
          }
          if (isReducedMotionScaleOne(d.prop, d.value)) {
            addFinding(
              "reduced-motion-scale-leak",
              "warn",
              pb.path,
              pb.lineOf(d.index),
              "Setting `scale: 1` or `transform: scale(1)` under prefers-reduced-motion still triggers scale transitions or leaves active scaling; use `scale: none; transform: none;`."
            );
          }
        }
      }

      const state = classifySelectorState(r.selector, r.media);
      const qualifiers = extractStateQualifiers(r.selector, r.media);
      const lane = mask === MODE_R ? "reduce" : mask === MODE_N ? "no-preference" : "any";
      const strippedSel = stripStateSelector(r.selector);
      const baseSel = `${pb.path}::${lane}::${strippedSel}`;
      if (!baseStates.has(baseSel)) {
        baseStates.set(baseSel, {
          path: pb.path,
          lane,
          selector: strippedSel,
          role: detectComponentRole(r.selector),
          baseTransitions: [],
          hoverRule: null,
          openTimings: [],
          closeTimings: [],
          closeEasings: [],
        });
      }
      const entry = baseStates.get(baseSel);

      const groupKey = `${pb.path}::${strippedSel}`;
      if (!transitionGroups.has(groupKey)) {
        transitionGroups.set(groupKey, {
          path: pb.path,
          selector: strippedSel,
          transitionWrites: [],
          allDecls: [],
          stateMutations: [],
        });
      }
      const group = transitionGroups.get(groupKey);
      const specificity = computeSelectorSpecificity(r.selector);

      for (const d of r.decls) {
        if (d.prop === "transition" || d.prop === "transition-property" || d.prop === "transition-duration") {
          if (mask & MODE_R) hasReducedMotionExposure = true;
          const resolved = resolveVars(d.value, customProps);
          const items = d.prop === "transition" ? parseTransitionItems(resolved.value) : [];
          if (d.prop === "transition") {
            if (qualifiers.size === 0 || state === "open") entry.baseTransitions.push(...items);
            if (state === "open") items.forEach((it) => it.ms > 0 && entry.openTimings.push(it.ms));
            if (state === "closing") {
              items.forEach((it) => {
                if (it.ms > 0) entry.closeTimings.push(it.ms);
                if (it.ease) entry.closeEasings.push({ ease: it.ease, line: pb.lineOf(d.index) });
              });
            }
          }
          if (d.prop === "transition" || d.prop === "transition-property") {
            const isAll =
              (d.prop === "transition" && items.some((it) => it.prop === "all")) ||
              (d.prop === "transition-property" && /\ball\b/i.test(resolved.value));
            const declId = nextDeclId++;
            const writeRec = {
              id: declId,
              kind: d.prop,
              isAll,
              mask,
              state,
              qualifiers,
              selector: r.selector,
              specificity,
              important: Boolean(d.important),
              offset: pb.offset + d.index,
              line: pb.lineOf(d.index),
              survivingChangedProps: isAll ? new Set() : null,
            };
            group.transitionWrites.push(writeRec);
            if (isAll) group.allDecls.push(writeRec);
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
          if (mask & MODE_R) hasReducedMotionExposure = true;
        } else {
          if (qualifiers.size > 0 && (VISUAL_PROPS.has(d.prop) || LAYOUT_PROPS.has(d.prop))) {
            group.stateMutations.push({
              prop: d.prop,
              mask,
              state,
              qualifiers,
              selector: r.selector,
              line: pb.lineOf(d.index),
            });
          }
          if (state === "hover" && VISUAL_PROPS.has(d.prop)) {
            entry.hoverRule = entry.hoverRule || { line: pb.lineOf(d.index), props: new Set() };
            entry.hoverRule.props.add(d.prop);
          }
          // Check literal scale(0) entry/exit (any rule) and extreme pre-scale (< 0.90) on UI chrome overlays.
          if (d.prop === "transform" || d.prop === "scale") {
            if (isLiteralScaleZero(d.prop, d.value)) {
              addFinding(
                "scale-from-zero",
                "warn",
                pb.path,
                pb.lineOf(d.index),
                "Avoid animating from or to literal scale(0); start overlays from 0.93-0.98 with transform-origin bound to the resolved trigger edge."
              );
            } else if (entry.role) {
              const sm = d.value.match(/scale(?:3d)?\(\s*(-?\d*\.?\d+)/i) || (d.prop === "scale" ? d.value.match(/^(-?\d*\.?\d+)/) : null);
              if (sm) {
                const sc = parseFloat(sm[1]);
                if (sc > 0 && sc < 0.9) {
                  addFinding(
                    "scale-too-deep",
                    "warn",
                    pb.path,
                    pb.lineOf(d.index),
                    `${entry.role.role} starts from scale(${sc}); start anchored/modal overlays from 0.93-0.98 so they do not collapse or zoom theatrically.`
                  );
                }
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
      if (kf.scope.mask & MODE_R) hasReducedMotionExposure = true;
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
          if ((d.prop === "transform" || d.prop === "scale") && isLiteralScaleZero(d.prop, d.value)) {
            addFinding(
              "scale-from-zero",
              "warn",
              pb.path,
              pb.lineOf(d.index),
              `@keyframes '${kf.name}' uses literal scale(0); start overlays from 0.93-0.98 with resolved transform-origin instead.`
            );
          }
        }
      }
    }
  }

  // Resolve per-mode winning transitions for transition:all and state mutations.
  for (const group of transitionGroups.values()) {
    if (group.allDecls.length === 0) continue;
    for (const mut of group.stateMutations) {
      for (const modeBit of [MODE_R, MODE_N]) {
        if ((mut.mask & modeBit) === 0) continue;
        let winner = null;
        for (const w of group.transitionWrites) {
          if ((w.mask & modeBit) === 0) continue;
          if (!isSubsetSet(w.qualifiers, mut.qualifiers)) continue;
          if (!winner || compareTransitionWrites(w, winner) > 0) {
            winner = w;
          }
        }
        if (winner && winner.isAll) {
          winner.survivingChangedProps.add(mut.prop);
        }
      }
    }
    for (const ta of group.allDecls) {
      const changed = [...ta.survivingChangedProps];
      const changedLayout = changed.filter((p) => LAYOUT_PROPS.has(p));
      const hint = changed.length
        ? `Replace 'transition: all' with the exact properties changed across states: ${changed.join(", ")}.`
        : "Replace 'transition: all' with explicit compositor properties (e.g. transform, opacity, background-color).";
      addFinding("transition-all", "warn", group.path, ta.line, hint);
      if (changedLayout.length) {
        addFinding(
          "layout-animation",
          "warn",
          group.path,
          ta.line,
          `'transition: all' animates layout property ${changedLayout.join(", ")} across states; animate transform, opacity, or clip-path instead.`
        );
      }
    }
  }

  for (const entry of baseStates.values()) {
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
      hasReducedMotionExposure = true;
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

  if (hasReducedMotionExposure && !hasReduceMediaGuard) {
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
    coverage_available: true,
    scanned_files: files.length,
    findings_count: findings.length,
    findings,
  };
}

function main(argv) {
  let target = null;
  let jsonOut = false;
  let minScore = 80;
  let strict = false;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--json") jsonOut = true;
    else if (a === "--strict" || a === "--fail-on-error") strict = true;
    else if (a === "--min-score") {
      const raw = argv[++i];
      if (raw === undefined || raw.trim() === "") {
        console.error("--min-score requires a number between 0 and 100");
        return 2;
      }
      const parsed = Number(raw);
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > 100) {
        console.error(`Invalid --min-score value: ${raw}`);
        return 2;
      }
      minScore = parsed;
    } else if (a === "--help" || a === "-h") {
      console.log("Usage: node scripts/static_motion_scan.mjs [dir-or-file] [--json] [--min-score 0..100] [--strict]");
      return 0;
    } else if (!a.startsWith("-")) {
      if (target !== null) {
        console.error(`Unexpected extra target argument: ${a} (pass a single directory or file)`);
        return 2;
      }
      target = a;
    } else {
      console.error(`Unknown flag: ${a}`);
      return 2;
    }
  }

  const result = scanProject(resolve(target ?? "."));
  if (jsonOut) {
    console.log(JSON.stringify(result, null, 2));
  } else if (!result.coverage_available) {
    console.log(`Static Motion Scan: unavailable (files=0, findings=${result.findings_count})`);
    for (const f of result.findings) {
      console.log(`  [${f.severity.toUpperCase()}] ${f.rule} @ ${f.path} — ${f.message}`);
    }
  } else {
    console.log(`Static Motion Scan: score=${result.score}/100 (files=${result.scanned_files}, findings=${result.findings_count})`);
    for (const f of result.findings) {
      const loc = f.line > 0 ? `${f.path}:${f.line}` : f.path;
      console.log(`  [${f.severity.toUpperCase()}] ${f.rule} @ ${loc} — ${f.message}`);
    }
  }
  const hasBlockingFinding = strict && result.findings.some((f) => f.severity === "major" || f.severity === "warn");
  return !result.coverage_available && (strict || minScore > 0) ? 1 : (result.score < minScore || hasBlockingFinding ? 1 : 0);
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  try {
    process.exit(main(process.argv.slice(2)));
  } catch (err) {
    console.error(`static_motion_scan error: ${err?.message || err}`);
    process.exit(2);
  }
}
