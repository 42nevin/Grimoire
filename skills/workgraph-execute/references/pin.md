# Pin / Unpin

A pinned shortcut is a standalone skill directory whose only job is to forward to one
command of this skill, so the user can type `$foundation` instead of
`$workgraph-execute foundation`.

Load this file when the user **explicitly** asks to pin, unpin, or list shortcuts for
this skill. Never create or remove a shortcut unasked: it writes into the user's
personal skills root, outside the project write scope this task was given, so it
needs its own authorization. A pinned shortcut grants no authority — the released task
plan still supplies the mission, inputs, adjustments, and acceptance.

## Pin

Create `<skills-root>/<command>/SKILL.md` for the requested command, where
`<skills-root>` is the personal skills directory of the running harness
(`~/.codex/skills` for Codex desktop). Report the exact path you created.

```markdown
---
name: foundation
description: "Pinned shortcut for the workgraph-execute foundation command. Load the workgraph-execute skill and follow its foundation playbook; the text of this shortcut is not a task contract."
---

This is a pinned shortcut for the `foundation` command of the `workgraph-execute`
skill. Load that skill — its SKILL.md, then `references/foundation.md` — passing along
any arguments provided here, and follow its instructions. The released task plan still
governs the mission and its acceptance.
```

Set the same `<command>` in `name:` and in the body. Keep the description factual:
it tells a future session what to load, not what the mission is.

Alongside it, write `agents/openai.yaml` so the shortcut is never triggered
implicitly, matching this skill's own policy:

```yaml
policy:
  allow_implicit_invocation: false
```

## Unpin

Remove the shortcut directory you created, and nothing else. Do not touch the parent
skill, the task plan, or the user's project.

## Report

Say which commands are now pinned and where. If a newly pinned shortcut is not
listed by the harness afterwards, say that plainly and let the user decide whether a
new session is needed; do not claim it works, and do not "fix" it by editing anything
else.
