---
name: maintain-docs
description: Maintain canonical repository documentation while distinguishing enduring concepts and cross-application vision from current implementation. Use only when explicitly invoked.
---

# Maintain repository documentation

Perform routine documentation maintenance for the current repository. Keep `docs/`
small, current in its claims, and canonical. Make the changes directly and preserve
unrelated work. Follow the repository's documentation index and Records convention.

## Distinguish meaning from implementation

Maintain two distinct kinds of durable context:

- **Concepts and vision:** domain definitions, semantic principles, long-term product
  direction and cross-application relationships. These can remain canonical even
  when the current application does not implement them.
- **Current implementation:** concrete ownership, architecture, interfaces, supported
  behavior and operational constraints. Verify implementation claims against the
  current code and configuration.

Do not delete or archive a concept merely because it is unimplemented, belongs to a
sibling application, or describes a longer-term vision. Add a short scope note to
identify which application or horizon a claim concerns. Distinguish intended meaning
from present capabilities without rewriting either to match the other. Unresolved
product/domain decisions require the Principal's confirmation before dependent changes.

Use existing separation when available. `concepts/` and `implementation/` are suitable
folder names when mixed content needs separation; `runbooks/` can retain recurring
procedures. Do not impose these names on an already clear structure. Keep the index
explicit about the distinction and link between concepts and their implementations
where useful. Separate mixed sections or move implementation detail to its canonical
owner instead of discarding the conceptual material.

## Review and edit

Review `docs/` by each document's present role, not its filename, age, size or former
importance. Inspect relevant source when needed to establish whether a claim is current.

- Keep durable concepts, semantics, architecture, interfaces, conventions and recurring
  project procedures. Prefer consolidating overlapping material into an existing owner.
- Move task-specific plans, investigations, implementation logs, migration records,
  progress reports, completed checklists, validation reports and superseded proposals
  with historical value to the repository's Records location, normally
  `../records/YYYY/MM-DD/`. Preserve useful historical material as such, outside normal
  documentation navigation. A long-term concept is not a task plan merely because its
  implementation lies in the future.
- Delete material with neither canonical nor meaningful historical value; Git history
  is sufficient preservation. Remove stale, duplicated, completed or superseded sections
  from otherwise-current documents. Retain current compatibility and recovery contracts
  even when they originated in a migration.
- Fix links and references affected by moves or deletions, including references outside
  `docs/`. Do not create summaries or archive indexes merely to preserve old material.
- Do not introduce governance, specifications or new decisions. Change structure only
  as needed to keep canonical owners and the concept/implementation distinction clear.

Smallness is an outcome of removing duplication and task residue, not a file-count or
line-count target. Do not run unrelated refactors, stage changes or commit unless requested.

## Verify and finish

Verify that:

- remaining documents support current or recurring work, including interpreting the
  project's enduring concepts and vision;
- current implementation claims and broader conceptual claims are clearly distinguishable;
- historical material is outside normal documentation/navigation paths;
- the index reaches the remaining canonical documents and no references unintentionally
  depend on moved or deleted files;
- repository-required checks pass for the appropriate source. When checking the real
  index without staging edits, report that it does not validate the new working-tree edits.

Finish with a concise summary of what was kept, consolidated, moved or deleted,
validation results, and ambiguous material deliberately retained with its reason.
