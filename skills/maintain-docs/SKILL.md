---
name: maintain-docs
description: Maintain canonical repository documentation while distinguishing enduring concepts and cross-application vision from current implementation. Use only when explicitly invoked.
---

# Maintain Repository Documentation

Keep `docs/` small, current in its claims, and canonical. Edit directly while preserving unrelated work; do not run unrelated refactors, stage, or commit unless requested.

## Distinguish Meaning From Implementation

Maintain two distinct durable layers:
- **Concepts & vision**: domain definitions, semantic principles, long-term direction, and cross-application relationships. **Never delete or archive a concept merely because the current app does not implement it yet** or because it spans sibling apps—add a brief scope/horizon note instead.
- **Current implementation**: concrete ownership, architecture, interfaces, supported behavior, and operational constraints—verify claims against actual code and config.

Preserve existing clear folder structures (use `concepts/`, `implementation/`, `runbooks/` only when mixed content needs separation). Separate mixed sections rather than discarding conceptual material. Never rewrite either concept or code to hide a contradiction—retain and flag unresolved product/domain conflicts for user/Principal confirmation.

## Review & Edit Rules

Evaluate each doc by **present role** (not filename, age, size, or past importance):
- **Keep & consolidate**: durable concepts, semantics, architecture, interfaces, conventions, and recurring runbooks; consolidate overlaps into one canonical owner.
- **Move to historical records**: completed task plans, investigations, implementation/migration logs, checklists, validation reports, and superseded proposals with historical value → relocate to the repository's designated historical records/archive location (outside normal doc navigation). Do **not** create archive summary indexes; a future-horizon concept is not a task plan.
- **Delete**: scratch/stale/duplicated material with neither canonical nor historical value (Git history suffices). Remove stale/completed sections from current docs, **but retain active compatibility and recovery contracts** even when migration-originated.
- **Repair links**: fix every link/reference affected by moves or deletions, including outside `docs/` (e.g., `README.md`). Do not introduce new governance, specs, or decisions. Smallness is an outcome of removing residue, not a file/line quota.

## Verify & Finish

Confirm: (1) remaining docs support current/enduring work; (2) concept vs implementation claims are clearly separated; (3) historical records live outside doc navigation; (4) the index reaches all canonical docs with zero broken links; (5) repository checks pass (explicitly noting if an index check does not validate unstaged working-tree edits).

**Required closing summary**: end with a concise summary of kept, consolidated, moved, and deleted docs, validation results, and deliberately retained ambiguous items with reasons.
