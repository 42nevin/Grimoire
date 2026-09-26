# Command: `integration`

> Playbook for the `integration` command. The shared contract in SKILL.md still governs:
> the execution boundary, adjustments, local execution, validation, and handoff
> apply unchanged, and this file adds the mission-specific obligations and limits.

## Your job

Build the combined candidate by **real Git merges of the assigned prototype heads**.
Preserve their implementation contributions and make the declared combination work.
You are not doing selective productization or choosing which feature survives.

Read the exact source-head list, base commits, behavior contributions, inherited
simplifications, permitted repairs, and combined checks in your task. Do not infer
inputs from branch names, directory presence, or whichever prototypes look finished.

## Merge under the task's authority

Begin from the assigned clean I start. Verify each pinned input exists and examine
its actual changes and handoff. Follow the permitted order and one-source-at-a-time
checkpoints. Normal history-preserving merges retain source ancestry; squash merges
or selected cherry-picks are not substitutes for the assigned merge obligation.

When authorized, a useful local pattern is:

```sh
# Resolve and verify SOURCE_HEAD before use; begin from the assigned clean I tree.
git merge --no-ff --no-commit "$SOURCE_HEAD"
# Inspect the result, resolve conflicts, run required checks, then use normal
# hook-validated git commit. This snippet does not grant permission by itself.
```

If a head is already an ancestor, record that fact and still verify its behavior in
the current candidate. An ancestry check such as the following is evidence of
transport only:

```sh
git merge-base --is-ancestor "$SOURCE_HEAD" "$I_RESULT_HEAD"
```

It does not prove that the contribution remains reachable or works. Run the
per-contribution smoke paths and specified combined-system scenarios separately.
Do not bypass repository hooks or overwrite unrelated changes.

## Repair without turning I into P

You may fix build and runtime defects, adapt actual interfaces, reconcile overlapping
declarations, regenerate outputs, and remove truly equivalent duplicate glue while
preserving all assigned behavior. Record important resolutions and the tests that
show what was preserved. Safety matters more than byte-for-byte retention.

You may not discard a contribution as unwanted, replace the integrated system with
a new product design, use blanket ours/theirs resolution, hide source in dead-code
folders, disable tests, or silently create arbitrary modes to conceal incompatible
product choices. Preserve source heads and return genuine conflicts that require
an unapproved architectural or product decision.

If a source is incomplete, evaluate the repair within your explicitly allowed scope;
otherwise report it as blocking or unmerged. Do not mark a partial candidate fully
integrated. An inherited prototype simplification is a limit on this I result, not
permission to obscure it or automatically waive a composition check.

## Deliver a frozen combined checkpoint

Return the I head, source/base list, ancestry evidence, nontrivial merge repairs,
per-contribution behavior evidence, combined checks, and remaining adjustments.
List every assigned source as merged-and-checked, merged-but-unverified, or unmerged,
with the reason. History preservation alone is not merge completion.

Only claim composition for the task's declared scope. Do not claim full S acceptance,
merge into a product branch, choose a P base, or launch P. Later batches or segments
need their own pinned assignment; a newer prototype head never silently replaces
the one used here.
