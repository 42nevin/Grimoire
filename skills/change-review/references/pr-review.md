# Pull Request Diff Review (`change-review`)

PR Diff Review mode of [change-review](../SKILL.md) (shared read-only checkout, 5-rung outside-diff blast-radius ladder, run-proven filter, suppression hygiene, and S1 floor live in Core). Standalone or human PR diff critique (`0` repo source edits, `0` unauthorized remote comments).

## 1. Diff-Anchored Scope & Risk-First Depth

- **Diff required, not unconditionally a build**: PR review requires a diff (missing diff or critical context -> withhold approval and name the exact gap without filing a finding or `@@@task`). A reachable changed-line contract breach can suffice without an executed build; complete clean diffs (`0` findings) approve with `0` tasks.
- **Risk-first depth & provenance**: scale depth by **risk, not line count** (auth, crypto, IPC, value/permission transfer, external calls, or guard removal = HIGH even on 2 lines). Check `git blame`/log on removed guards or lines from prior `fix`/`CVE`/`security` commits, plus directional **spec-to-code parity** when a spec governs (code satisfying a spec invariant by stricter/different means = `🟡` doc drift; code appearing to enforce an invariant while omitting a reachable path = `🔴`/`🟠` defect).
- **Evidence & sibling variants**: anchor every finding to changed lines; require a cleaned disposable probe (or side-blind pre/post verification via [../../empirical-root-cause-spike/scripts/dual_worktree_repro.py](../../empirical-root-cause-spike/scripts/dual_worktree_repro.py)) or explicit `file:line` reachable contract breach (elevate untested HIGH-risk branches), and honor documented non-unsafe deliberate quirks. On bug/security fixes, verify **sibling root-cause variants** across adjacent paths and intact baseline behavior rather than single-input point patches.

## 2. Output, Finding Tasks & Authorized Recheck

- **Local review note**: in authorized Spec or `PR Review #<number>` note, emit a 1–2 sentence summary + `✅ Approved` | `⚠️ Needs Changes` | `❌ Request Changes`.
- **Findings & optional tasks**: per finding, write `<= 2` sentences (`🔴`|`🟠`|`🟡`) + optional permitted `@@@task` (`severity/title`, explanation, `Suggested Fix`, `filePath` + `startLine`/`endLine`).
- **Authorized delegation & recheck**: respect `teamAgents: ["scout"]`—delegate fixes only to an explicitly authorized `implementor` by existing task ID (or route via an authorized dispatcher if the roster bars direct delegation; never expand the roster or infer permission), and verify the fix diff + evidence before resolving.
