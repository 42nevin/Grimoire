# Pin / Unpin Command Shortcuts

Load **only** when the user explicitly asks to pin, unpin, or list standalone `$<command>` shortcuts (e.g., `$foundation` -> `$workgraph-execute foundation`). Never create/remove shortcuts unasked—writing to the user's personal skills root is outside project write scope and requires explicit authorization. Shortcuts grant no task authority (`wg-task/1` still governs).

## Pin
Create `<skills-root>/<command>/SKILL.md` (`<skills-root>` = running harness personal skills dir, e.g., `~/.codex/skills` for Codex desktop) and report exact paths:

```markdown
---
name: <command>
description: "Pinned shortcut for the workgraph-execute <command> command. Load workgraph-execute and follow its <command> playbook; this shortcut is not a task contract."
---

Pinned shortcut for `workgraph-execute` `<command>`. Load `workgraph-execute/SKILL.md`, then `references/<command>.md`, passing along arguments. The released task plan still governs mission and acceptance.
```

Also write `<skills-root>/<command>/agents/openai.yaml`:
```yaml
policy:
  allow_implicit_invocation: false
```

## Unpin & Report
Remove only the created shortcut directory (never touch `workgraph-execute`, task plans, or project files). Report pinned paths accurately; if the harness does not list a new shortcut yet, state so plainly without editing other files.
