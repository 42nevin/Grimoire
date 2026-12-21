#!/usr/bin/env node
"use strict";

/**
 * Multi-width horizontal-overflow & CSS @container breakpoint sweep probe.
 *
 * Browser injection:
 *   await window.__viewportProbe.settle();
 *   const res = window.__viewportProbe.measure();
 *
 * Headless CLI mode (requires `playwright` resolvable from PW_DIR or cwd):
 *   PW_DIR=. node viewport-sweep-probe.js <base-url> <route>... [--step 40] [--at 639,640]
 */
(function initViewportProbe() {
  function attachBrowserProbe() {
    const state = { width: null, sizes: null, marks: null };
    const clipping = /auto|scroll|hidden|clip/;
    const freezeCss =
      "*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important;caret-color:transparent!important}";

    const formatLabel = (el) => {
      const id = el.id ? `#${CSS.escape(el.id)}` : "";
      const classes = Array.from(el.classList)
        .slice(0, 2)
        .map((c) => `.${CSS.escape(c)}`)
        .join("");
      return el.localName + id + classes;
    };

    const isHorizontallyClipped = (el) => {
      for (
        let p = el.parentElement;
        p && p !== document.body && p !== document.documentElement;
        p = p.parentElement
      ) {
        if (clipping.test(getComputedStyle(p).overflowX)) return true;
      }
      return false;
    };

    const findOverflowOffenders = () => {
      const edge = document.documentElement.clientWidth;
      const hits = [];
      for (const el of document.body.querySelectorAll("*")) {
        if (el.ownerSVGElement) continue;
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height || (r.right <= edge + 0.5 && r.left >= -0.5)) continue;
        const cs = getComputedStyle(el);
        if (cs.visibility === "hidden" || isHorizontallyClipped(el)) continue;
        hits.push({ el, left: Math.round(r.left), right: Math.round(r.right) });
      }
      return hits.filter((h) => !hits.some((o) => o !== h && h.el.contains(o.el)));
    };

    const collectSelectors = (list, out) => {
      const acc = out || [];
      for (const rule of list) {
        if (rule.selectorText) {
          acc.push(rule.selectorText.replace(/::?[\w-]*(?:\([^)]*\))?(?=,|$)/g, ""));
        }
        if (rule.cssRules) collectSelectors(rule.cssRules, acc);
      }
      return acc;
    };

    const collectContainerRules = (list, out) => {
      const acc = out || [];
      for (const rule of list) {
        if (typeof CSSContainerRule !== "undefined" && rule instanceof CSSContainerRule) {
          acc.push(rule);
        } else if (rule.cssRules) {
          collectContainerRules(rule.cssRules, acc);
        }
      }
      return acc;
    };

    const nearestContainer = (el, name, boxes) => {
      for (let p = el.parentElement; p; p = p.parentElement) {
        if (boxes.has(p) && (!name || getComputedStyle(p).containerName.split(" ").includes(name))) {
          return p;
        }
      }
      return null;
    };

    const thresholdsByContainer = (boxes) => {
      const marks = new Map();
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      for (const sheet of document.styleSheets) {
        let rules = [];
        try {
          rules = collectContainerRules(sheet.cssRules);
        } catch (_err) {
          rules = [];
        }
        for (const rule of rules) {
          if (!/width|inline-size/.test(rule.containerQuery)) continue;
          for (const selector of collectSelectors(rule.cssRules)) {
            let matched = [];
            try {
              matched = document.querySelectorAll(selector);
            } catch (_err) {
              matched = [];
            }
            for (const el of matched) {
              const box = nearestContainer(el, rule.containerName, boxes);
              if (!box) continue;
              const em = parseFloat(getComputedStyle(box).fontSize) || rem;
              const units = { px: 1, em, rem };
              const set = marks.get(box) || new Set();
              for (const m of rule.containerQuery.matchAll(/(\d*\.?\d+)(px|rem|em)/g)) {
                set.add(Number(m[1]) * units[m[2]]);
              }
              marks.set(box, set);
            }
          }
        }
      }
      return marks;
    };

    const contentInlineSize = (el) => {
      const cs = getComputedStyle(el);
      const sides = ["paddingLeft", "paddingRight", "borderLeftWidth", "borderRightWidth"];
      return el.getBoundingClientRect().width - sides.reduce((sum, s) => sum + (parseFloat(cs[s]) || 0), 0);
    };

    const measure = () => {
      const width = innerWidth;
      const scroll = document.documentElement.scrollWidth - document.documentElement.clientWidth;
      const hits = findOverflowOffenders();
      const lines = [];
      const failed = scroll > 0 || hits.length > 0;
      if (failed) {
        lines.push(`${width}px scrolls ${Math.max(scroll, 0)}px sideways`);
        for (const h of hits.slice(0, 5)) {
          lines.push(`  ${formatLabel(h.el)} spans ${h.left} to ${h.right}`);
        }
        if (hits.length > 5) lines.push(`  ${hits.length - 5} more`);
      }

      const boxes = Array.from(document.body.querySelectorAll("*")).filter((el) =>
        /size/.test(getComputedStyle(el).containerType)
      );
      if (!state.marks) state.marks = thresholdsByContainer(new Set(boxes));
      const sizes = boxes.map(contentInlineSize);
      const crossings = new Set();
      boxes.forEach((el, idx) => {
        if (!state.sizes || state.sizes[idx] === undefined) return;
        for (const threshold of state.marks.get(el) || []) {
          if ((state.sizes[idx] < threshold) !== (sizes[idx] < threshold)) {
            crossings.add(
              `  ${formatLabel(el)} crosses ${Math.round(threshold)}px between ${state.width}px and ${width}px`
            );
          }
        }
      });
      lines.push(...crossings);
      state.width = width;
      state.sizes = sizes;
      return { width, failed, scroll, lines };
    };

    const settle = async () => {
      if (!document.getElementById("viewport-probe-freeze")) {
        const style = document.createElement("style");
        style.id = "viewport-probe-freeze";
        style.textContent = freezeCss;
        document.head.append(style);
      }
      document.querySelectorAll('img[loading="lazy"]').forEach((img) => {
        img.loading = "eager";
      });
      scrollTo(0, document.documentElement.scrollHeight);
      await new Promise((done) => setTimeout(done, 300));
      scrollTo(0, 0);
      await Promise.all([
        document.fonts.ready,
        ...Array.from(document.images).map((img) => img.decode().catch(() => {})),
      ]);
    };

    window.__viewportProbe = { measure, settle };
  }

  if (typeof window !== "undefined") {
    attachBrowserProbe();
    return;
  }

  if (typeof process !== "undefined" && typeof require === "function" && require.main === module) {
    (async () => {
      const fs = require("node:fs");
      const path = require("node:path");
      const { createRequire } = require("node:module");
      const { parseArgs } = require("node:util");

      const { values, positionals } = parseArgs({
        allowPositionals: true,
        options: {
          step: { type: "string", default: "40" },
          at: { type: "string", default: "" },
        },
      });
      const [base, ...routes] = positionals;
      if (!base || !routes.length) {
        console.error("usage: node viewport-sweep-probe.js <base-url> <route>... [--step 40] [--at 639,640]");
        process.exit(2);
      }

      const step = Math.max(1, Number(values.step) || 40);
      const grid = Array.from({ length: Math.floor(1600 / step) + 1 }, (_, i) => 320 + i * step);
      const extra = values.at
        .split(",")
        .filter(Boolean)
        .map(Number)
        .filter((n) => Number.isFinite(n) && n > 0);
      const widths = Array.from(new Set([...grid, 1920, ...extra])).sort((a, b) => a - b);

      const localRequire = createRequire(path.join(path.resolve(process.env.PW_DIR || process.cwd()), "noop.js"));
      const { chromium } = localRequire("playwright");
      const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
      let anyFailure = false;

      try {
        const context = await browser.newContext({
          reducedMotion: "reduce",
          viewport: { width: widths[0], height: 900 },
        });
        await context.addInitScript("Math.random = () => 0.5");
        await context.addInitScript(fs.readFileSync(__filename, "utf8"));
        const page = await context.newPage();

        for (const route of routes) {
          await page.setViewportSize({ width: widths[0], height: 900 });
          await page.goto(new URL(route, base).href, { waitUntil: "networkidle" });
          await page.evaluate(() => window.__viewportProbe.settle());
          const rootFont = await page.evaluate(() => getComputedStyle(document.documentElement).fontSize);
          console.log(`${route} root font size ${rootFont}`);

          const runs = [];
          for (const [idx, width] of widths.entries()) {
            await page.setViewportSize({ width, height: 900 });
            await page.evaluate(
              () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
            );
            const result = await page.evaluate(() => window.__viewportProbe.measure());
            for (const line of result.lines) console.log(`${route} ${line}`);
            if (!result.failed) continue;
            anyFailure = true;
            const last = runs[runs.length - 1];
            if (last && last.end === idx - 1) {
              last.end = idx;
              if (result.scroll > last.scroll) {
                last.scroll = result.scroll;
                last.worst = width;
              }
            } else {
              runs.push({ start: idx, end: idx, worst: width, scroll: result.scroll });
            }
          }

          const summary = runs.map((r) => `${widths[r.start]}px..${widths[r.end]}px (worst ${r.worst}px)`);
          console.log(`${route} ${summary.length ? `fails at ${summary.join(", ")}` : "holds at every width"}`);
        }
      } finally {
        await browser.close();
      }
      if (anyFailure) process.exit(1);
    })().catch((err) => {
      console.error(err && err.stack ? err.stack : String(err));
      process.exit(1);
    });
  }
})();
