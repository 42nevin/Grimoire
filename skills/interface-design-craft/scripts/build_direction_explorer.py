#!/usr/bin/env python3
"""Build a zero-dependency offline side-by-side UI direction explorer, or index local UI packs.

Features:
  1. Generates a self-contained HTML comparison board (`direction-explorer.html`) from a JSON manifest
     comparing 2-6 design directions across Desktop (1280px) and Mobile (390px) viewports, with full-size
     inspection, keyboard navigation (Left/Right, 1-9, D/M), 4D orthogonality validation (layout,
     typography, palette, visual_anchor: any pair may share at most 1 trait), and one-click selection copy.
     Uses pure inline vanilla JS with strict CSP sandboxing (zero vendored JS frameworks).
  2. Optionally discovers locally installed asset packs under `${UI_PACKS_DIR}` or
     `${XDG_DATA_HOME:-$HOME/.local/share}/ui-packs` (`*/assets/cards/*/card.html` and
     `*/assets/previews/index.json`) by directory shape so installed native packages can be referenced
     on demand without active `SKILL.md` collisions.

Usage:
  python3 scripts/build_direction_explorer.py manifest.json --out direction-explorer.html [--enforce-orthogonal]
  python3 scripts/build_direction_explorer.py --list-packs [--packs-dir DIR] [--query TERM]
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_ASSET_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
TRAIT_AXES = ("layout", "typography", "palette", "visual_anchor")

EMBEDDABLE_MIMES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
}

STORAGE_SHIM = (
    "<script>(()=>{const mem=()=>{const m=new Map();return{get length(){return m.size},"
    "key:i=>[...m.keys()][i]??null,getItem:k=>m.has(String(k))?m.get(String(k)):null,"
    "setItem:(k,v)=>{m.set(String(k),String(v))},removeItem:k=>{m.delete(String(k))},clear:()=>m.clear()}};"
    "for(const n of['localStorage','sessionStorage']){try{window[n].length}catch{"
    "Object.defineProperty(window,n,{value:mem(),configurable:true})}}})();</script>"
)


def default_packs_dir() -> Path:
    explicit = os.environ.get("UI_PACKS_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return (base / "ui-packs").resolve()


def discover_local_packs(packs_root: Path, query: str = "") -> dict[str, Any]:
    """Scan local native asset packages by directory structure (`*/assets/cards/*`, `*/assets/previews/index.json`)."""
    q = query.strip().lower()
    cards: list[dict[str, Any]] = []
    previews: list[dict[str, Any]] = []
    if not packs_root.is_dir():
        return {"packs_dir": str(packs_root), "available": False, "card_archetypes": [], "visual_anchors": []}

    for card_html in sorted(packs_root.glob("*/assets/cards/*/card.html")):
        if card_html.is_symlink():
            continue
        card_dir = card_html.parent
        slug = card_dir.name
        files = {
            ext: str(card_dir / f"card.{ext}")
            for ext in ("html", "css", "js")
            if (card_dir / f"card.{ext}").is_file()
        }
        if q and q not in slug.lower():
            continue
        cards.append({"id": slug, "dir": str(card_dir), "files": files})

    for idx_path in sorted(packs_root.glob("*/assets/previews/index.json")):
        if idx_path.is_symlink():
            continue
        try:
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items = raw if isinstance(raw, list) else raw.get("items", raw.get("styles", []))
        if not isinstance(items, list):
            continue
        preview_dir = idx_path.parent
        for entry in items:
            if not isinstance(entry, dict):
                continue
            aid = str(entry.get("id") or entry.get("code") or entry.get("slug") or "")
            name = str(entry.get("name") or entry.get("title") or aid)
            haystack = json.dumps(entry, ensure_ascii=False).lower()
            if q and q not in haystack:
                continue
            img_rel = entry.get("image") or entry.get("file") or (f"{aid}.webp" if aid else "")
            img_path = (preview_dir / str(img_rel)).resolve() if img_rel else None
            previews.append(
                {
                    "id": aid,
                    "name": name,
                    "image": str(img_path) if (img_path and img_path.is_file()) else None,
                    "meta": {
                        k: v
                        for k, v in entry.items()
                        if k in ("group", "category", "device", "palette", "tone", "medium", "summary")
                    },
                }
            )

    return {
        "packs_dir": str(packs_root),
        "available": bool(cards or previews),
        "card_archetypes_count": len(cards),
        "visual_anchors_count": len(previews),
        "card_archetypes": cards,
        "visual_anchors": previews,
    }


def _norm_trait(val: str) -> str:
    return re.sub(r"\s+", " ", val.strip().lower())


def check_orthogonality(candidates: list[dict[str, Any]]) -> list[str]:
    """Verify any two non-baseline directions share at most 1 trait across the 4 primary axes."""
    non_base = [c for c in candidates if not c.get("baseline")]
    warnings: list[str] = []
    for i in range(len(non_base)):
        for j in range(i + 1, len(non_base)):
            a, b = non_base[i], non_base[j]
            shared: list[str] = []
            for axis in TRAIT_AXES:
                va = _norm_trait(str(a.get(axis, "")))
                vb = _norm_trait(str(b.get(axis, "")))
                if va and vb and va == vb:
                    shared.append(axis)
            if len(shared) > 1:
                warnings.append(
                    f"Directions '{a['name']}' and '{b['name']}' share {len(shared)}/4 axes "
                    f"({', '.join(shared)}); orthogonal exploration allows at most 1 shared axis."
                )
    return warnings


def inline_local_html_images(html_text: str, html_dir: Path, budget: list[int]) -> str:
    """Inline relative `<img src="...">` assets into data: URIs so srcdoc previews stay portable."""

    def repl(match: re.Match[str]) -> str:
        prefix, quote, rel = match.group(1), match.group(2), match.group(3)
        if rel.startswith(("data:", "http://", "https://", "#", "blob:")):
            return match.group(0)
        cand = (html_dir / rel.split("?", 1)[0].split("#", 1)[0]).resolve()
        ext = cand.suffix.lower()
        mime = EMBEDDABLE_MIMES.get(ext) or mimetypes.guess_type(cand.name)[0]
        if not cand.is_file() or not mime:
            return match.group(0)
        size = cand.stat().st_size
        if size > MAX_ASSET_BYTES or budget[0] + size > MAX_TOTAL_BYTES:
            raise ValueError(f"embedded asset {cand} exceeds size cap ({size} B)")
        budget[0] += size
        b64 = base64.b64encode(cand.read_bytes()).decode("ascii")
        return f"{prefix}{quote}data:{mime};base64,{b64}{quote}"

    return re.sub(r"(\bsrc\s*=\s*)(['\"])([^'\"]+)\2", repl, html_text, flags=re.IGNORECASE)


def load_candidate(raw: dict[str, Any], idx: int, base_dir: Path, budget: list[int]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"candidates[{idx}] must be an object")
    name = str(raw.get("name") or f"Direction {idx + 1}").strip()
    kind = str(raw.get("kind") or "").strip().lower()
    source = str(raw.get("source") or "").strip()
    if not source:
        raise ValueError(f"candidates[{idx}] ('{name}') is missing 'source'")

    if not kind:
        parsed = urlsplit(source)
        if parsed.scheme in ("http", "https"):
            kind = "url"
        elif Path(source).suffix.lower() in EMBEDDABLE_MIMES:
            kind = "image"
        else:
            kind = "html"

    entry: dict[str, Any] = {
        "id": str(raw.get("id") or f"dir-{idx + 1}"),
        "name": name,
        "concept": str(raw.get("concept") or raw.get("summary") or "").strip(),
        "layout": str(raw.get("layout") or "").strip(),
        "typography": str(raw.get("typography") or "").strip(),
        "palette": str(raw.get("palette") or "").strip(),
        "visual_anchor": str(raw.get("visual_anchor") or raw.get("anchor") or "").strip(),
        "traits": [str(x).strip() for x in raw.get("traits", []) if str(x).strip()],
        "baseline": bool(raw.get("baseline", False)),
        "interactive": bool(raw.get("interactive", True)),
        "kind": kind,
    }

    if kind == "url":
        parsed = urlsplit(source)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError(
                f"candidates[{idx}] ('{name}'): url kind only permits localhost/127.0.0.1 dev servers; got {source}"
            )
        entry["url"] = source
    elif kind == "image":
        img_path = (base_dir / source).resolve()
        if not img_path.is_file():
            raise ValueError(f"candidates[{idx}] ('{name}'): image not found: {img_path}")
        size = img_path.stat().st_size
        if size > MAX_ASSET_BYTES or budget[0] + size > MAX_TOTAL_BYTES:
            raise ValueError(f"candidates[{idx}] ('{name}'): image {img_path} exceeds size budget")
        budget[0] += size
        mime = EMBEDDABLE_MIMES.get(img_path.suffix.lower()) or "image/png"
        entry["dataUri"] = f"data:{mime};base64," + base64.b64encode(img_path.read_bytes()).decode("ascii")
    elif kind == "html":
        html_path = (base_dir / source).resolve()
        if not html_path.is_file():
            raise ValueError(f"candidates[{idx}] ('{name}'): HTML file not found: {html_path}")
        size = html_path.stat().st_size
        if size > MAX_ASSET_BYTES or budget[0] + size > MAX_TOTAL_BYTES:
            raise ValueError(f"candidates[{idx}] ('{name}'): HTML {html_path} exceeds size budget")
        budget[0] += size
        text = html_path.read_text(encoding="utf-8")
        text = inline_local_html_images(text, html_path.parent, budget)
        csp = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src data:; "
            + ("script-src 'unsafe-inline';" if entry["interactive"] else "script-src 'none';")
        )
        csp_tag = f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        shim = STORAGE_SHIM if entry["interactive"] else ""
        if re.search(r"<head\b[^>]*>", text, flags=re.IGNORECASE):
            text = re.sub(
                r"(<head\b[^>]*>)",
                lambda m: m.group(1) + csp_tag + shim,
                text,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            text = f"<!doctype html><head>{csp_tag}{shim}</head><body>{text}</body>"
        entry["srcdoc"] = text
    else:
        raise ValueError(f"candidates[{idx}] ('{name}'): unsupported kind {kind!r} (expected html, image, or url)")

    return entry


EXPLORER_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: http://localhost:* http://127.0.0.1:*; frame-src http://localhost:* http://127.0.0.1:*;">
<title>__TITLE__</title>
<style>
  :root {
    color-scheme: dark light;
    --bg: #0f1115; --surface: #171a21; --border: #2a2f3a;
    --text: #eef0f4; --muted: #9aa2b2; --accent: #4f8cff; --accent-ink: #ffffff;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f4f5f7; --surface: #ffffff; --border: #dcdfe6;
      --text: #14171f; --muted: #5b6372; --accent: #1d5eff; --accent-ink: #ffffff;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text); font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
  header {
    position: sticky; top: 0; z-index: 20; display: flex; flex-wrap: wrap; gap: 12px;
    align-items: center; justify-content: space-between; padding: 10px 16px;
    background: var(--surface); border-bottom: 1px solid var(--border);
  }
  .title-group { display: flex; align-items: baseline; gap: 10px; }
  .title-group h1 { margin: 0; font-size: 15px; font-weight: 600; }
  .title-group span { color: var(--muted); font-size: 12px; }
  .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .seg { display: inline-flex; border: 1px solid var(--border); border-radius: 7px; overflow: hidden; }
  button {
    appearance: none; border: 0; background: transparent; color: var(--text);
    padding: 6px 11px; font: inherit; font-size: 12.5px; cursor: pointer;
  }
  button[aria-pressed="true"] { background: var(--accent); color: var(--accent-ink); font-weight: 600; }
  button.primary { background: var(--accent); color: var(--accent-ink); border-radius: 7px; font-weight: 600; }
  .warn-banner {
    margin: 12px 16px 0; padding: 9px 12px; border-radius: 8px;
    border: 1px solid #d97706; background: rgba(217, 119, 6, 0.12); font-size: 12.5px;
  }
  main.grid {
    display: grid; gap: 16px; padding: 16px;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 400px), 1fr));
  }
  main.single { display: block; padding: 16px; }
  .card {
    display: flex; flex-direction: column; background: var(--surface);
    border: 1px solid var(--border); border-radius: 10px; overflow: hidden;
  }
  .card.active { outline: 2px solid var(--accent); outline-offset: -2px; }
  .card-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--border);
  }
  .card-head h2 { margin: 0; font-size: 14px; font-weight: 600; }
  .badge {
    display: inline-block; padding: 2px 7px; border-radius: 999px;
    font-size: 11px; border: 1px solid var(--border); color: var(--muted); margin-left: 6px;
  }
  .meta { padding: 8px 14px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--muted); }
  .meta p { margin: 0 0 6px; color: var(--text); }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; }
  .chip { padding: 2px 7px; border-radius: 5px; background: var(--bg); border: 1px solid var(--border); font-size: 11px; }
  .stage {
    position: relative; width: 100%; overflow: auto; background: #00000010;
    display: flex; justify-content: center; padding: 10px;
  }
  .frame-wrap {
    position: relative; overflow: hidden; background: #fff;
    border: 1px solid var(--border); border-radius: 6px; transform-origin: top center;
  }
  iframe { border: 0; display: block; background: #fff; }
  img.preview { display: block; width: 100%; height: auto; }
</style>
</head>
<body>
<header>
  <div class="title-group">
    <h1 id="board-title"></h1>
    <span id="board-hint">Keys: 1-9 focus, Left/Right cycle, D/M viewport, G grid/single</span>
  </div>
  <div class="controls">
    <div class="seg" role="group" aria-label="Layout mode">
      <button type="button" id="mode-grid" aria-pressed="true">Side-by-Side</button>
      <button type="button" id="mode-single" aria-pressed="false">Actual Size (1:1)</button>
    </div>
    <div class="seg" role="group" aria-label="Viewport width">
      <button type="button" id="vp-desktop" aria-pressed="true">Desktop 1280</button>
      <button type="button" id="vp-mobile" aria-pressed="false">Mobile 390</button>
    </div>
    <button type="button" class="primary" id="copy-choice">Copy Focused Choice</button>
  </div>
</header>
<div id="warnings"></div>
<main id="board" class="grid"></main>
<script>
const DATA = /*__EXPLORER_DATA__*/ null;
const state = { mode: "grid", viewport: "desktop", focused: 0 };

const board = document.getElementById("board");
const titleEl = document.getElementById("board-title");
const warnEl = document.getElementById("warnings");
const copyBtn = document.getElementById("copy-choice");

titleEl.textContent = DATA.title || "Design Direction Explorer";
if (DATA.warnings && DATA.warnings.length) {
  warnEl.className = "warn-banner";
  warnEl.textContent = DATA.warnings.join(" | ");
}

function vpSpec() {
  return state.viewport === "mobile" ? { w: 390, h: 844 } : { w: 1280, h: 820 };
}

function selectText(cand) {
  return `Selected direction: ${cand.name} (${cand.id})${cand.concept ? " — " + cand.concept : ""}`;
}

async function copySelection(idx) {
  state.focused = idx;
  const cand = DATA.candidates[idx];
  const text = selectText(cand);
  try {
    await navigator.clipboard.writeText(text);
    copyBtn.textContent = `Copied: ${cand.name}`;
  } catch {
    window.prompt("Copy selected direction:", text);
  }
  setTimeout(() => { copyBtn.textContent = "Copy Focused Choice"; }, 1800);
  render();
}

function render() {
  document.getElementById("mode-grid").setAttribute("aria-pressed", String(state.mode === "grid"));
  document.getElementById("mode-single").setAttribute("aria-pressed", String(state.mode === "single"));
  document.getElementById("vp-desktop").setAttribute("aria-pressed", String(state.viewport === "desktop"));
  document.getElementById("vp-mobile").setAttribute("aria-pressed", String(state.viewport === "mobile"));
  board.className = state.mode;
  board.replaceChildren();

  const { w, h } = vpSpec();
  const list = state.mode === "single" ? [[DATA.candidates[state.focused], state.focused]] : DATA.candidates.map((c, i) => [c, i]);

  for (const [cand, idx] of list) {
    const card = document.createElement("section");
    card.className = "card" + (idx === state.focused ? " active" : "");
    card.addEventListener("click", () => { if (state.focused !== idx) { state.focused = idx; render(); } });

    const head = document.createElement("div");
    head.className = "card-head";
    const h2 = document.createElement("h2");
    h2.textContent = `${idx + 1}. ${cand.name}`;
    if (cand.baseline) {
      const b = document.createElement("span");
      b.className = "badge";
      b.textContent = "Baseline";
      h2.appendChild(b);
    }
    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "primary";
    pick.textContent = "Select";
    pick.addEventListener("click", (e) => { e.stopPropagation(); copySelection(idx); });
    head.append(h2, pick);
    card.appendChild(head);

    const axes = [
      cand.layout && `Layout: ${cand.layout}`,
      cand.typography && `Type: ${cand.typography}`,
      cand.palette && `Palette: ${cand.palette}`,
      cand.visual_anchor && `Anchor: ${cand.visual_anchor}`,
      ...(cand.traits || []),
    ].filter(Boolean);
    if (cand.concept || axes.length) {
      const meta = document.createElement("div");
      meta.className = "meta";
      if (cand.concept) {
        const p = document.createElement("p");
        p.textContent = cand.concept;
        meta.appendChild(p);
      }
      if (axes.length) {
        const chips = document.createElement("div");
        chips.className = "chips";
        for (const t of axes) {
          const s = document.createElement("span");
          s.className = "chip";
          s.textContent = t;
          chips.appendChild(s);
        }
        meta.appendChild(chips);
      }
      card.appendChild(meta);
    }

    const stage = document.createElement("div");
    stage.className = "stage";
    const wrap = document.createElement("div");
    wrap.className = "frame-wrap";

    if (cand.kind === "image") {
      wrap.style.width = state.mode === "single" ? `${w}px` : "100%";
      const img = document.createElement("img");
      img.className = "preview";
      img.src = cand.dataUri;
      img.alt = cand.name;
      wrap.appendChild(img);
    } else {
      const scale = state.mode === "single" ? 1 : (state.viewport === "mobile" ? 0.85 : 0.42);
      wrap.style.width = `${Math.round(w * scale)}px`;
      wrap.style.height = `${Math.round(h * scale)}px`;
      const frame = document.createElement("iframe");
      frame.width = String(w);
      frame.height = String(h);
      frame.style.width = `${w}px`;
      frame.style.height = `${h}px`;
      frame.style.transform = `scale(${scale})`;
      frame.style.transformOrigin = "0 0";
      frame.setAttribute("sandbox", cand.interactive ? "allow-scripts" : "");
      if (cand.kind === "url") frame.src = cand.url;
      else frame.srcdoc = cand.srcdoc;
      wrap.appendChild(frame);
    }
    stage.appendChild(wrap);
    card.appendChild(stage);
    board.appendChild(card);
  }
}

document.getElementById("mode-grid").addEventListener("click", () => { state.mode = "grid"; render(); });
document.getElementById("mode-single").addEventListener("click", () => { state.mode = "single"; render(); });
document.getElementById("vp-desktop").addEventListener("click", () => { state.viewport = "desktop"; render(); });
document.getElementById("vp-mobile").addEventListener("click", () => { state.viewport = "mobile"; render(); });
copyBtn.addEventListener("click", () => copySelection(state.focused));

window.addEventListener("keydown", (e) => {
  if (e.target && /^(INPUT|TEXTAREA)$/.test(e.target.tagName)) return;
  if (e.key === "ArrowRight") { state.focused = (state.focused + 1) % DATA.candidates.length; render(); }
  else if (e.key === "ArrowLeft") { state.focused = (state.focused - 1 + DATA.candidates.length) % DATA.candidates.length; render(); }
  else if (e.key === "d" || e.key === "D") { state.viewport = "desktop"; render(); }
  else if (e.key === "m" || e.key === "M") { state.viewport = "mobile"; render(); }
  else if (e.key === "g" || e.key === "G") { state.mode = state.mode === "grid" ? "single" : "grid"; render(); }
  else if (/^[1-9]$/.test(e.key)) {
    const n = Number(e.key) - 1;
    if (n < DATA.candidates.length) { state.focused = n; render(); }
  }
});

render();
</script>
</body>
</html>
"""


def build_explorer(manifest_path: Path, out_path: Path, *, enforce_orthogonal: bool = False) -> dict[str, Any]:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        title = "Design Direction Explorer"
        raw_candidates = raw
    elif isinstance(raw, dict):
        title = str(raw.get("title") or "Design Direction Explorer").strip()
        raw_candidates = raw.get("candidates") or raw.get("directions") or []
    else:
        raise ValueError("manifest must be a JSON object with 'candidates' or a JSON array")

    if not isinstance(raw_candidates, list) or len(raw_candidates) < 1:
        raise ValueError("manifest requires at least 1 candidate")

    budget = [0]
    base_dir = manifest_path.resolve().parent
    candidates = [load_candidate(c, idx, base_dir, budget) for idx, c in enumerate(raw_candidates)]
    warnings = check_orthogonality(candidates)
    if enforce_orthogonal and warnings:
        raise ValueError("Orthogonality check failed:\n  - " + "\n  - ".join(warnings))

    payload = {"title": title, "candidates": candidates, "warnings": warnings}
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html_out = EXPLORER_TEMPLATE.replace("__TITLE__", escape(title)).replace(
        "/*__EXPLORER_DATA__*/ null", safe_json
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_out, encoding="utf-8")
    return {
        "output": str(out_path.resolve()),
        "candidates": len(candidates),
        "embedded_bytes": budget[0],
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build an offline side-by-side design direction explorer or inspect local UI asset packs."
    )
    parser.add_argument("manifest", nargs="?", type=Path, help="Path to direction manifest.json.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("direction-explorer.html"),
        help="Output HTML path (default: ./direction-explorer.html).",
    )
    parser.add_argument(
        "--enforce-orthogonal",
        action="store_true",
        help="Fail with exit code 1 if any pair of directions shares > 1 of (layout, typography, palette, visual_anchor).",
    )
    parser.add_argument(
        "--list-packs",
        action="store_true",
        help="Inspect optional local asset packs installed under --packs-dir / $UI_PACKS_DIR.",
    )
    parser.add_argument("--packs-dir", type=Path, default=None, help="Override local UI asset packs root directory.")
    parser.add_argument("--query", default="", help="Filter --list-packs results by keyword.")
    args = parser.parse_args(argv)

    if args.list_packs:
        root = args.packs_dir.expanduser().resolve() if args.packs_dir else default_packs_dir()
        print(json.dumps(discover_local_packs(root, args.query), indent=2))
        return 0

    if not args.manifest:
        parser.print_help()
        return 2

    try:
        summary = build_explorer(args.manifest, args.out, enforce_orthogonal=args.enforce_orthogonal)
        print(json.dumps(summary, indent=2))
        return 0
    except ValueError as err:
        sys.stderr.write(f"build_direction_explorer error: {err}\n")
        return 1 if "Orthogonality check failed" in str(err) else 2
    except (OSError, json.JSONDecodeError) as err:
        sys.stderr.write(f"build_direction_explorer error: {err}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
