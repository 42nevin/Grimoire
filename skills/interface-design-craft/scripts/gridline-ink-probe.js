#!/usr/bin/env node
"use strict";

/**
 * Layout gridline diagnostic. DOM Ranges are text boxes, not painted glyphs.
 *
 * Browser injection:
 *   window.__gridlineProbe({ draw: true, containers: "aside, nav, header, section" })
 *
 * Headless CLI mode (requires `playwright` resolvable from PW_DIR or cwd):
 *   PW_DIR=. node gridline-ink-probe.js <url> <outDir> [width=1440] [prepModule]
 *
 * Optional CLI env vars:
 *   CHROMIUM_PATH, SCHEME (light|dark), CONTAINERS, EXPECTED_CONTAINERS, TAG.
 * Use prepModule to wait for a populated app state. No measured rows or a
 * target-count mismatch fails. MISS requires review; STRICT=1 makes it fail.
 */
(function initGridlineProbe() {
  function measureGridlines(opts) {
    const options = opts || {};
    const draw = options.draw !== false;
    const TOL = 1;
    document.querySelectorAll("[data-gridline]").forEach((n) => n.remove());

    const containerSelector =
      options.containers ||
      [
        "aside",
        "nav",
        "header",
        "section",
        "article",
        '[role="dialog"]',
        '[role="menu"]',
        '[role="listbox"]',
        '[data-slot="dialog-content"]',
        '[data-slot="sheet-content"]',
        '[data-slot="popover-content"]',
        '[data-slot="dropdown-menu-content"]',
        '[data-slot="card"]',
      ].join(", ");

    const isTransparent = (c) => !c || /rgba\(0,\s*0,\s*0,\s*0\)|transparent/.test(c);
    const isVisible = (el) => {
      const cs = getComputedStyle(el);
      return cs.visibility !== "hidden" && parseFloat(cs.opacity) > 0;
    };
    const shouldSkip = (el) => Boolean(el.closest(".sr-only, [data-gridline], canvas"));

    // Estimate SVG geometry (getBBox + CTM + half strokeWidth) rather than viewBox slack.
    const measureIconRect = (el) => {
      const r = el.getBoundingClientRect();
      if (el.tagName.toLowerCase() !== "svg") return r;
      try {
        const b = el.getBBox();
        const m = el.getScreenCTM();
        if (!m || !b.width || !b.height) return r;
        const stroked = el.querySelector("[stroke-width]") || el;
        const cs = getComputedStyle(stroked);
        const half = cs.stroke === "none" ? 0 : (parseFloat(cs.strokeWidth) || 0) / 2;
        const x0 = m.a * (b.x - half) + m.e;
        const x1 = m.a * (b.x + b.width + half) + m.e;
        const y0 = m.d * (b.y - half) + m.f;
        const y1 = m.d * (b.y + b.height + half) + m.f;
        return new DOMRect(x0, y0, x1 - x0, y1 - y0);
      } catch (_err) {
        return r;
      }
    };

    const isVisualBox = (el) => {
      if (el.matches('[role="tab"], [role="tablist"], [data-slot="tabs-indicator"]')) return false;
      if (/^(TR|TD|TH|TBODY|THEAD|TABLE)$/.test(el.tagName)) return false;
      const cs = getComputedStyle(el);
      const hasFill = !isTransparent(cs.backgroundColor);
      const hasFullBorder = ["Left", "Right", "Top", "Bottom"].every(
        (side) => parseFloat(cs[`border${side}Width`]) > 0 && !isTransparent(cs[`border${side}Color`])
      );
      const hasShadow = Boolean(cs.boxShadow && cs.boxShadow !== "none");
      return hasFill || hasFullBorder || hasShadow;
    };

    const outerControlBox = (el, container, cr) => {
      let box = null;
      for (let a = el; a && a !== container; a = a.parentElement) {
        const r = a.getBoundingClientRect();
        if (r.width < cr.width - 4 && r.height <= 64 && isVisualBox(a)) box = a;
      }
      return box;
    };

    const containers = Array.from(new Set(document.querySelectorAll(containerSelector))).filter((c) => {
      const r = c.getBoundingClientRect();
      return r.width > 120 && r.height > 24 && isVisible(c);
    });

    const results = [];
    for (const c of containers) {
      const cr = c.getBoundingClientRect();
      const items = [];
      const seenBoxes = new Set();

      const walker = document.createTreeWalker(c, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const text = node.textContent.trim();
        if (!text) continue;
        const el = node.parentElement;
        if (!el || shouldSkip(el) || !isVisible(el)) continue;
        const box = outerControlBox(el, c, cr);
        if (box) {
          if (!seenBoxes.has(box)) {
            seenBoxes.add(box);
            items.push({ r: box.getBoundingClientRect(), kind: "box", t: `[${text.slice(0, 18)}]` });
          }
          continue;
        }
        // Range positions measure text layout, including side bearings.
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const r of range.getClientRects()) {
          if (r.width > 1) items.push({ r, kind: "text", t: text.slice(0, 18) });
        }
      }

      c.querySelectorAll("svg, img, input, [role='checkbox'], [role='switch']").forEach((el) => {
        if (shouldSkip(el) || !isVisible(el) || (el.parentElement && el.parentElement.closest("svg"))) return;
        const r = el.getBoundingClientRect();
        if (r.width < 6 || r.width > 64 || r.height > 64) return;
        const box = outerControlBox(el.parentElement, c, cr);
        if (box) {
          if (!seenBoxes.has(box)) {
            seenBoxes.add(box);
            items.push({ r: box.getBoundingClientRect(), kind: "box", t: "[icon]" });
          }
          return;
        }
        items.push({ r: measureIconRect(el), kind: "icon", t: `<${el.tagName.toLowerCase()}>` });
      });

      const inside = items.filter(
        (i) =>
          i.r.height > 0 &&
          i.r.left >= cr.left - 1 &&
          i.r.right <= cr.right + 1 &&
          i.r.top >= cr.top - 1 &&
          i.r.bottom <= cr.bottom + 1
      );

      const rows = [];
      inside
        .sort((a, b) => a.r.top + a.r.bottom - (b.r.top + b.r.bottom))
        .forEach((item) => {
          const cy = (item.r.top + item.r.bottom) / 2;
          let row = rows.find((r) => Math.abs(r.cy - cy) < 6);
          if (!row) {
            row = { cy, items: [] };
            rows.push(row);
          }
          row.items.push(item);
        });

      const rowEdges = rows.map((row) => {
        const leadItem = row.items.reduce((a, b) => (a.r.left <= b.r.left ? a : b));
        const trailItem = row.items.reduce((a, b) => (a.r.right >= b.r.right ? a : b));
        const centres = row.items.map((i) => (i.r.top + i.r.bottom) / 2);
        const label =
          leadItem.kind === "icon"
            ? row.items
                .filter((i) => i.kind === "text" && i.r.left > leadItem.r.right)
                .sort((a, b) => a.r.left - b.r.left)[0]
            : undefined;
        return {
          y: Math.round(row.cy - cr.top),
          left: Math.round(leadItem.r.left - cr.left),
          leftKind: leadItem.kind,
          lt: leadItem.t,
          iconCentre:
            leadItem.kind === "icon" ? Math.round((leadItem.r.left + leadItem.r.right) / 2 - cr.left) : undefined,
          label: label ? Math.round(label.r.left - cr.left) : undefined,
          labelText: label ? label.t : undefined,
          right: Math.round(cr.right - trailItem.r.right),
          rightKind: trailItem.kind,
          rt: trailItem.t,
          trailCentre: Math.round(cr.right - (trailItem.r.left + trailItem.r.right) / 2),
          centreSpread: Number((Math.max(...centres) - Math.min(...centres)).toFixed(1)),
        };
      });

      const dominant = (key, pred) => {
        const filterFn = pred || (() => true);
        const hist = {};
        rowEdges
          .filter((e) => e[key] !== undefined && filterFn(e))
          .forEach((e) => {
            hist[e[key]] = (hist[e[key]] || 0) + 1;
          });
        return Object.entries(hist)
          .sort((a, b) => b[1] - a[1])
          .map(([px, count]) => ({ px: Number(px), count }));
      };

      const reachesTrailing = (e) => e.right < cr.width / 4;
      const near = (v, line) => line !== undefined && Math.abs(v - line) <= TOL;
      const sharedCentre = (key, filterFn) => {
        const top = dominant(key, filterFn)[0];
        if (!top) return undefined;
        const count = rowEdges.filter((e) => (!filterFn || filterFn(e)) && near(e[key], top.px)).length;
        return count >= 2 ? top.px : undefined;
      };

      const lines = {
        lead: (dominant("left", (e) => e.leftKind !== "box")[0] || {}).px,
        iconCentre: sharedCentre("iconCentre"),
        label: (dominant("label")[0] || {}).px,
        box: (dominant("left", (e) => e.leftKind === "box")[0] || {}).px,
        trailing: (dominant("right", reachesTrailing)[0] || {}).px,
        trailCentre: sharedCentre("trailCentre", reachesTrailing),
      };

      const outliers = rowEdges.flatMap((e) => {
        const misses = [];
        const leadLine = e.leftKind === "box" ? lines.box : lines.lead;
        const onRail =
          [lines.lead, lines.box, lines.label].some((l) => near(e.left, l)) || near(e.iconCentre, lines.iconCentre);
        if (leadLine !== undefined && !onRail) {
          misses.push({ y: e.y, edge: "leading", px: e.left, line: leadLine, item: e.lt });
        }
        if (e.label !== undefined && !near(e.label, lines.label)) {
          misses.push({ y: e.y, edge: "label", px: e.label, line: lines.label, item: e.labelText });
        }
        if (e.iconCentre !== undefined && lines.iconCentre !== undefined && !near(e.iconCentre, lines.iconCentre)) {
          misses.push({ y: e.y, edge: "icon-column", px: e.iconCentre, line: lines.iconCentre, item: e.lt });
        }
        if (reachesTrailing(e) && !near(e.right, lines.trailing) && !near(e.trailCentre, lines.trailCentre)) {
          misses.push({ y: e.y, edge: "trailing", px: e.right, line: lines.trailing, item: e.rt });
        }
        if (e.centreSpread > 1) {
          misses.push({ y: e.y, edge: "vertical-centre", px: e.centreSpread, line: 0, item: `${e.lt} ... ${e.rt}` });
        }
        return misses;
      });

      const heading = c.querySelector("h1, h2, h3, [role='heading']");
      const name =
        c.getAttribute("aria-label") ||
        (heading ? heading.textContent.trim().slice(0, 30) : "") ||
        c.dataset.slot ||
        c.tagName.toLowerCase();

      results.push({
        container: name,
        measurement: "layout boxes and estimated SVG geometry",
        x: Math.round(cr.left),
        w: Math.round(cr.width),
        lines,
        outliers,
        rows: rowEdges,
      });

      if (draw) {
        const drawGuide = (x, color) => {
          const div = document.createElement("div");
          div.dataset.gridline = "";
          Object.assign(div.style, {
            position: "fixed",
            left: `${x}px`,
            top: `${cr.top}px`,
            height: `${cr.height}px`,
            width: "0",
            borderLeft: `1px dashed ${color}`,
            zIndex: "2147483646",
            pointerEvents: "none",
          });
          document.body.appendChild(div);
        };
        if (lines.lead !== undefined) drawGuide(cr.left + lines.lead, "rgba(255,90,90,0.95)");
        if (lines.box !== undefined && lines.box !== lines.lead) drawGuide(cr.left + lines.box, "rgba(255,90,90,0.5)");
        if (lines.iconCentre !== undefined) drawGuide(cr.left + lines.iconCentre, "rgba(255,90,90,0.35)");
        if (lines.label !== undefined) drawGuide(cr.left + lines.label, "rgba(255,90,90,0.95)");
        if (lines.trailing !== undefined) drawGuide(cr.right - lines.trailing, "rgba(90,200,255,0.95)");
        if (lines.trailCentre !== undefined) drawGuide(cr.right - lines.trailCentre, "rgba(255,190,60,0.6)");
      }
    }
    return results;
  }

  if (typeof window !== "undefined") {
    window.__gridlineProbe = measureGridlines;
    return;
  }

  if (typeof process !== "undefined" && typeof require === "function" && require.main === module) {
    (async () => {
      const fs = require("node:fs");
      const path = require("node:path");
      const { createRequire } = require("node:module");
      const { pathToFileURL } = require("node:url");

      const [, , url, outDir, widthArg, prepPath] = process.argv;
      const width = Number(widthArg || "1440");
      if (!url || !outDir || !Number.isSafeInteger(width) || width <= 0) {
        console.error("usage: node gridline-ink-probe.js <url> <outDir> [width=1440] [prepModule]");
        process.exit(2);
      }

      const localRequire = createRequire(path.join(path.resolve(process.env.PW_DIR || process.cwd()), "noop.js"));
      const { chromium } = localRequire("playwright");
      const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
      try {
        const page = await browser.newPage({
          viewport: { width, height: 900 },
          deviceScaleFactor: 2,
          colorScheme: process.env.SCHEME || "no-preference",
        });
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        const response = await page.goto(url, { waitUntil: "load", timeout: 120000 });
        if (response && !response.ok()) throw new Error(`HTTP ${response.status()}`);
        if (prepPath) {
          const mod = await import(pathToFileURL(path.resolve(prepPath)).href);
          if (typeof mod.default !== "function") throw new Error("prepModule must export a default readiness function");
          await mod.default(page);
        }
        await page.evaluate(async () => { await document.fonts.ready; });
        const report = await page.evaluate(measureGridlines, { containers: process.env.CONTAINERS });

        fs.mkdirSync(outDir, { recursive: true });
        const parsed = new URL(url);
        const target = parsed.protocol === "file:" ? parsed.pathname.split("/").pop() : parsed.pathname;
        const baseSlug = (target || "root").replace(/\W+/g, "-").replace(/^-|-$/g, "") || "root";
        const slug = `${baseSlug}-${width}${process.env.TAG ? `-${process.env.TAG}` : ""}`;
        fs.writeFileSync(path.join(outDir, `${slug}.json`), JSON.stringify(report, null, 2) + "\n");
        await page.screenshot({ path: path.join(outDir, `${slug}.png`) });

        if (errors.length) throw new Error(errors.join("; "));
        const measured = report.filter(c => c.rows.length > 0).length;
        const misses = report.reduce((n, c) => n + c.outliers.length, 0);
        const expected = process.env.EXPECTED_CONTAINERS;
        console.log(`Layout only: ${measured}/${report.length} containers with rows; ${misses} outliers.`);
        if (!measured || (expected !== undefined && (Number(expected) !== measured || measured !== report.length))) {
          console.log(`INCONCLUSIVE: expected ${expected ?? "at least one"} populated container(s).`);
          process.exitCode = 1;
        } else if (misses) {
          console.log("Review offsets against intended alignment; these are not glyph-ink measurements.");
          if (process.env.STRICT === "1") process.exitCode = 1;
        }
        const fmt = (v) => (v === undefined ? "-" : `${v}px`);
        for (const c of report) {
          const { lead, box, iconCentre, label, trailing, trailCentre } = c.lines;
          console.log(`\n## ${c.container}  x${c.x} w${c.w}`);
          console.log(
            `   lead ${fmt(lead)}  box ${fmt(box)}  icon-centre ${fmt(iconCentre)}  label ${fmt(label)}  trailing ${fmt(trailing)}  trail-centre ${fmt(trailCentre)}`
          );
          for (const o of c.outliers) {
            console.log(`   MISS y${o.y} ${o.edge}: ${o.px}px vs ${o.line}px  ${o.item}`);
          }
        }
        console.log(`\ncapture: ${path.join(outDir, `${slug}.png`)}`);
      } finally {
        await browser.close();
      }
    })().catch((err) => {
      console.error(err && err.stack ? err.stack : String(err));
      process.exit(1);
    });
  }
})();
