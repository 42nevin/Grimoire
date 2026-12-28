# Upstream Lock & Distillation Ledger (`transitions-agent`)

- **Upstream**: `https://github.com/Jakubantalik/transitions.dev.git` (`main` @ `cc33d357f8b58122b30d722fd08468a16ca30716`, `2026-12-27T11:01:47+01:00`)
- **Locked Snapshot**: `12` files, `200943` bytes, `tree_sha256=4be4ff40e06db977...`
- **Triaged Units**: `12` total (`helper`=12)
- **Disposition Breakdown**: `distilled_into`=8, `excluded`=4

## 1. Build & Execution Wrapper Helpers (12)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `agent-bin-transitions-agent.mjs` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Reauthored zero-dependency static CSS/JSX/Vue/Svelte motion anti-pattern and missing-choreography CLI entry point in static_motion_scan.mjs. |
| `agent-lib-catalog.mjs` | `excluded` | `none` | — | Excluded commercial recipe-slug catalog mapper coupled to external recipe-specs.json slugs. |
| `agent-lib-components.mjs` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Distilled UI component archetype detector (modal/dialog, drawer/sheet, dropdown/popover, accordion, tabs, toast, tooltip) flagging abrupt mount/unmount conditionals without motion hooks into static_motion_scan.mjs. |
| `agent-lib-css.mjs` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Distilled zero-dependency CSS rule/media-query/custom-property duration & easing tokenizer and styled-JSX/Vue/Svelte style-block extractor into static_motion_scan.mjs. |
| `agent-lib-describe.mjs` | `excluded` | `none` | — | Excluded PR-comment prose formatter specific to the upstream GitHub Action bot. |
| `agent-lib-env.mjs` | `excluded` | `none` | — | Excluded upstream cloud worker/API environment key loader. |
| `agent-lib-fix.mjs` | `excluded` | `none` | — | Excluded remote LLM autofix API client. |
| `agent-lib-report.mjs` | `distilled_into` | `P2` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Distilled severity-grouped human-readable and strict JSON diagnostic reporting into static_motion_scan.mjs. |
| `agent-lib-rules.mjs` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/static_motion_scan.mjs`, `skills/interface-design-craft/references/motion-and-microinteractions.md` | Distilled static motion lint rules (transition: all, layout-triggering properties, >1s UI durations, linear UI curves, close > open duration inversion, and prefers-reduced-motion tactile :active suppression leaks) into static_motion_scan.mjs and motion-and-microinteractions.md. |
| `agent-lib-scan.mjs` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Distilled cross-file CSS custom-property token pre-collection and multi-file static motion scan pipeline into static_motion_scan.mjs. |
| `agent-lib-usage.mjs` | `distilled_into` | `P2` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Distilled motion library presence detection (Framer Motion/Motion, GSAP, React Spring, AutoAnimate, Headless UI/Radix data-state hooks) to suppress false-positive missing-motion warnings in static_motion_scan.mjs. |
| `agent-lib-walk.mjs` | `distilled_into` | `P2` | `skills/interface-design-craft/scripts/static_motion_scan.mjs` | Distilled zero-dependency recursive source-tree walker with vendor/build/test-fixture exclusions into static_motion_scan.mjs. |
