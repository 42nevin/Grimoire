# Accessible UI & Visual-Parity Verification (`interface-design-craft`)

Standalone rendered audit and visual-parity mode without full design-craft bulk. For designing/building tokens, shells, forms, motion choreography, or ARIA widgets, load [../references/design.md](../references/design.md).

## 1. Product System & Experience-First Scope

- **Reuse the product's design system**: start from the product's semantic tokens, primitives, typography, and motion; do not introduce a second kit or hardcoded token substitutes (e.g., raw hex accents bypassing theme tokens). If multiple design docs conflict, report the conflict inventory before rewriting shared tokens; explicit redesigns stop after round 1 for confirmation before round 2.
- **Experience & variants**: optimize core-loop clarity and prompt feedback (inline actionable guidance over hover-only tooltips; fewer justified, polished controls over toggle sprawl). Compare **2–3 genuinely distinct throwaway variants** side by side **only** on novel unsettled interactions—never force variant boards or multi-round critiques on settled patterns or explicit micro-edits.

## 2. WCAG 2.2 AA, Interactive/Data States & Compositor Motion Hygiene

- **WCAG 2.2 AA obligations**:
  - Contrast: `>= 4.5:1` normal text, `>= 3:1` large text (**`18pt` / `24px` regular or `14pt` / `~18.66px` bold** per `1.4.3`) and non-text UI components/graphical indicators (`1.4.11`) across every supported theme.
  - Semantics & keyboard: semantic HTML before ARIA, logical heading hierarchy, accessible names on icon-only controls, full keyboard operability + visible `:focus-visible`, `0` color-only cues.
  - `2.5.8` Target Size (Minimum): `>= 24×24` CSS px (or qualifying spacing/equivalent/inline/UA/essential exception; prefer `>= 44×44px` on touch).
  - `2.4.11` Focus Not Obscured (Minimum): sticky headers, footers, toolbars, or floating bars must not fully hide the focused element.
  - `3.3.7` Redundant Entry: pre-populate or allow selecting previously entered data in multi-step flows.
  - `3.3.8` Accessible Authentication (Minimum): avoid cognitive-function tests; **never** block paste (`onPaste`) or password managers.
- **States, layout & motion**: verify `default / hover / active / focus / disabled / loading / actionable-error` + `empty / sparse / dense / success`; explicit media sizes (`0` CLS), `0` overlap or nested-scroll traps; preserve focus, drafts, and scroll position on update; prefer explicit compositor properties (`transform` / `opacity`—**never** `transition: all`) honoring `@media (prefers-reduced-motion: reduce)` (`scale: none; transform: none`, retaining gentle non-moving opacity transitions; never blanket `0.01ms !important` or `scale: 1`).

## 3. Explicit Visual-Parity Migrations (Hard Stops)

Apply strict pixel-parity rules **only** for explicit visual-parity migrations (never block ordinary redesigns on missing parity baselines):

1. **Freeze baseline BEFORE editing**: capture immutable reference renders across every required state, theme, and viewport **before** modifying production code. No pre-edit baseline = no parity claim.
2. **Migration order**: migrate shared primitives first, then one component per isolated owner (never bundle an unverified multi-component rewrite without per-owner diff checks).
3. **Agreed automated oracle**: verify via automated image diff (`pixel-diff == 0` for exact parity; e.g., [../scripts/visual_capture_compare.mjs](../scripts/visual_capture_compare.mjs)), never by eyeballing alone.
4. **Anti-shortcut bans**: **never** regenerate or overwrite baselines, loosen diff tolerances, or break HTML/ARIA semantics to hide a diff.
5. **Missing or suspect reference**: if the reference baseline is missing or looks defective, **stop and ask**—a missing/suspect reference blocks parity claims, **not** ordinary redesigns.

## 4. Rendered Proof, Probe Caveats & Routing

- **Populated rendered proof**: name the expected targets, interactive states, themes, and viewports up front; wait for real readiness and verify **populated renders** (never an empty loading shell), keyboard/focus behavior (including modal focus traps and Escape layering), and responsive widths. Missing targets, unexecuted/unavailable probes, or unresolved misses **preclude a pass**.
- **Probe boundaries & commands** (all bundled in `scripts/` / `assets/`; zero auto-installed hooks; if a runtime/browser/CLI is missing, disclose unavailable and apply manual checks—never claim pass):
  - **Gridlines** ([../scripts/gridline-ink-probe.js](../scripts/gridline-ink-probe.js)): diagnoses DOM layout boxes and estimated SVG geometry (`CONTAINERS`, `EXPECTED_CONTAINERS`, review `MISS`, `STRICT=1`; requires `playwright` via `PW_DIR`/cwd). **Layout boxes != painted glyph ink**—inspect rendered pixels for ink/stroke claims.
  - **Overflow** ([../scripts/viewport-sweep-probe.js](../scripts/viewport-sweep-probe.js)): samples widths for overflow and container crossings (`--ready` for a visible target, `--at` for breakpoints ±1px; requires `playwright` via `PW_DIR`/cwd). Sampled widths must include breakpoints and neighbors.
  - **Neither exit proves coverage** (exit `0` on empty/missing targets is vacuous).
  - **Static motion scan** ([../scripts/static_motion_scan.mjs](../scripts/static_motion_scan.mjs)): `node skills/interface-design-craft/scripts/static_motion_scan.mjs <target> --min-score 80` (add `--strict` to fail on any warn/major finding; exit `1` findings, `2` error; missing `node` → report unavailable).
  - **Live motion audit** ([../scripts/motion_audit_probe.mjs](../scripts/motion_audit_probe.mjs)): `node skills/interface-design-craft/scripts/motion_audit_probe.mjs <url-or-file> --audit` (requires local Chrome/Chromium/Edge; exit `1` objective defects, `2` unavailable → report not verified).
  - **Digit/card/PIN input lint** ([../assets/sg-rules.yml](../assets/sg-rules.yml)): trigger on OTP, card, PIN, CVV/CVC, or postal digit fields — require `type="text" inputmode="numeric"` with matching `autocomplete` (`one-time-code`, `cc-number`, `cc-csc`, `postal-code`), never `type="number"`, and allow paste stripping spaces/hyphens (`WCAG 3.3.8`). Run `ast-grep scan --rule skills/interface-design-craft/assets/sg-rules.yml <target>` (opt-in, 0 hooks; warning hits exit `0`—inspect stdout/JSON; `.vue`/`.svelte` unsupported in `ast-grep 0.51.3` → inspect templates manually; missing `ast-grep` CLI → report unavailable and inspect digit/card/PIN inputs manually, never claim clean).
- **Routing**: route UI/UX tokens, optical geometry, forms, motion choreography, and WAI-ARIA widget state machines to [../references/design.md](../references/design.md), charts/tables/small multiples to `data-visualization-craft`, browser layout/compositor mechanics to `typescript-craft`, live desktop E2E to `gui-e2e-verification`, and non-GUI suites to `local-verification-run`; test contracts and failure modes over CSS-class mirrors.
