# Command: `integration`

Shared `SKILL.md` rules apply unchanged.

- **Job**: build the combined candidate via **real history-preserving Git merges** of the exact assigned prototype heads, preserving every contribution and verifying combined behavior. Never infer inputs from branch names or directory state.
- **Merge discipline**: start from the assigned clean `I` base; verify each pinned `SOURCE_HEAD`; merge one source at a time in permitted order (never squash-merge or substitute cherry-picks):
  ```sh
  git merge --no-ff --no-commit "$SOURCE_HEAD"
  # inspect, resolve conflicts, run checks, then normal hook-validated git commit
  ```
- **Ancestry ≠ behavioral proof**: `git merge-base --is-ancestor "$SOURCE_HEAD" "$I_RESULT_HEAD"` proves Git transport/ancestry only—still run per-contribution smoke paths and declared combined-system checks (never bypass hooks or overwrite unrelated changes).
- **Permitted repairs (without turning `I` into `P`)**: fix build/runtime defects, adapt interfaces, reconcile overlapping declarations, regenerate outputs, deduplicate equivalent glue while keeping all assigned behavior alive.
- **Forbidden**: dropping a contribution to make it compile, clean-room product rewrites, blanket `ours`/`theirs`, burying code in dead folders, disabling tests, or hiding incompatible product choices behind ad-hoc flags (escalate real product conflicts as blockers). Inherited prototype simplifications remain explicit limits, not hidden waivers.
- **Deliver**: `I` head, source/base list, ancestry evidence, nontrivial merge repairs, per-contribution & combined checks, remaining adjustments, and per-source disposition (`merged-and-checked` | `merged-but-unverified` | `unmerged` + reason). Never claim full `S` acceptance, merge into product branches, or launch `P`.
