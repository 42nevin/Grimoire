# Method Notes and Sources

Optional background informing `SKILL.md` (not a mandatory reading step or evidence of a local defect; sources inspected 2026-09-25).

| Theme | Reference | Application in this audit |
| --- | --- | --- |
| Whole-system health | [Google Eng Practices — Code Review](https://google.github.io/eng-practices/review/reviewer/looking-for.html) | Review accumulated system integration and justified complexity, not isolated diffs or aesthetics. |
| Completing transitions | [Danilo Sato — Parallel Change](https://martinfowler.com/bliki/ParallelChange.html) | Trace expand/migrate/contract; require explicit retirement conditions (respecting real offline/data obligations). |
| Authoritative knowledge | [The Pragmatic Programmer — Tips 7, 15, 17](https://pragprog.com/tips/) | Consolidate shared authoritative rules/state, never merely similar-looking independent domain rules. |
| History as leads | [Adam Tornhill — Code Maat (Logical Coupling)](https://github.com/adamtornhill/code-maat#mining-logical-coupling) | Treat co-change as an investigative lead only (filter mass edits/squashes); no tool dependency implied. |
| Smells ≠ findings | [Martin Fowler — Code Smell](https://martinfowler.com/bliki/CodeSmell.html) | Investigate surface signals for legitimate boundaries before recommending removal or extraction. |
| Skill packaging | [OpenAI — Build skills](https://developers.openai.com/codex/skills/) | Keep operational workflow in `SKILL.md` and supporting notes here; model- and connector-agnostic. |

Validation note: frontmatter, links, and packaging checks are mechanical and do not prove audit efficacy on arbitrary repositories.
