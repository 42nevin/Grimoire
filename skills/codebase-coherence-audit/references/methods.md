# Method Notes and Sources

These sources informed the audit's design. They are supporting background, not a mandatory reading list or evidence that a particular repository has a defect. The workflow and reporting requirements in `SKILL.md` are a synthesis for this task, not a published standard.

Sources inspected on 2026-09-25. Recheck upstream details when a recommendation depends on a current API, tool version, or distribution mechanism. The original dates of established methods do not make them current empirical studies of coding agents.

## Whole-system code health

Google's review guidance asks whether a change integrates with the overall system, whether its complexity is justified, and whether supporting documentation should change or disappear with code. It explicitly considers complexity accumulated through many small changes.

Application here: review the accumulated system, not only isolated diffs. Trace interactions, and report concrete effects rather than enforcing aesthetic preferences. Do not import Google's process or testing choices wholesale.

Source: [Google Engineering Practices — What to look for in a code review](https://google.github.io/eng-practices/review/reviewer/looking-for.html).

## Completing transitions

Danilo Sato's 2014 description of Parallel Change separates expansion, consumer migration, and contraction. It also explains the cost of leaving the final phase unfinished.

Application here: investigate the old and new sides, remaining consumers, and retirement conditions. Coexistence alone is not a defect; existing data or clients can justify it. A recommendation must not add a replacement and omit the work needed to complete the transition.

Source: [Danilo Sato — Parallel Change](https://martinfowler.com/bliki/ParallelChange.html).

## Duplicated knowledge and change boundaries

The Pragmatic Programmer's tips describe DRY in terms of authoritative knowledge, alongside attention to the larger system and unwanted effects between unrelated components.

Application here: search for independently maintained rules and state, not just identical text. Consolidation is justified by shared semantics and reduced obligations, not visual similarity. Distinct rules that happen to look alike should not be forced together.

Source: [The Pragmatic Programmer — Tips 7, 15, and 17](https://pragprog.com/tips/).

## History as investigative evidence

Adam Tornhill's Code Maat documentation describes version-control analysis, including logical coupling between modules that repeatedly change together. Its documented filters also recognize noise from large changesets and unrelated content.

Application here: use targeted history to discover overlooked relationships or explain scaffolding. Co-change is a lead, not proof of a dependency, a defect, or causation. Squashed commits, mass edits, missing history, and branch scope require care. Code Maat is not a required dependency, and no tool execution is implied.

Source: [Adam Tornhill — Code Maat, especially Mining logical coupling](https://github.com/adamtornhill/code-maat#mining-logical-coupling).

## Smells are not findings

Martin Fowler's 2006 explanation distinguishes a surface signal from an established underlying problem.

Application here: long functions, duplication, and adapters deserve investigation, not automatic deletion or extraction. Require evidence and examine why the current structure might be intentional.

Source: [Martin Fowler — Code Smell](https://martinfowler.com/bliki/CodeSmell.html).

## Skill packaging

OpenAI's skill documentation describes an instruction-bearing `SKILL.md` with `name` and `description`, optional reference files, and focused trigger descriptions.

Application here: keep the operational workflow in `SKILL.md`, with this optional background separate. This package does not pin a model, install software, or declare connector dependencies.

Source: [OpenAI — Build skills](https://developers.openai.com/codex/skills/).

## Validation status

The package's front matter, file references, and archive contents can be checked mechanically. That does not establish its effectiveness at finding real repository defects. No live GPT-6 Astra repository audit or comparative agent evaluation was performed while authoring this skill.
