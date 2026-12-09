"""Reusable `run_workflow` script for empirical skill benchmarking.

Runs two complementary empirical evaluations driven by a declarative suite JSON:
  - Experiment A (Zero-Skill Shorthand Recall): tests which pattern/engineering shorthands
    models already recall accurately from weights (safe to compress) vs. which require inline glosses.
  - Experiment B (Blinded Behavioral Compliance): runs isolated tool-disabled agents across
    configurable arms (`no_skill`, `git_full`, `git_skill_only`, `worktree_full`, `worktree_skill_only`),
    shuffles/anonymizes responses, and grades them via independent blinded rubric evaluators.

Invoke via `run_workflow(ScriptPath="<repo>/tools/skill-benchmark/eval_workflow.py", Args={...})`.
See `workflow.json` and `README.md` for all parameters.
"""

import datetime
import json
import os
import random
import subprocess
from pathlib import Path

SCHEMA_VERSION = 1

# Resolve repository root portably (no hardcoded host paths)
_explicit_repo = args.get("repo")
_script_file = globals().get("__file__")
if _explicit_repo:
    REPO = Path(_explicit_repo).resolve()
elif _script_file and (Path(_script_file).resolve().parents[2] / "tools" / "skill-benchmark").is_dir():
    REPO = Path(_script_file).resolve().parents[2]
elif WORKSPACES and (Path(WORKSPACES[0]) / "tools" / "skill-benchmark").is_dir():
    REPO = Path(WORKSPACES[0]).resolve()
else:
    REPO = Path.cwd().resolve()

SUITE_PATH = Path(args.get("suite", "tools/skill-benchmark/suites/engineering-four-skills.json"))
if not SUITE_PATH.is_absolute():
    SUITE_PATH = (REPO / SUITE_PATH).resolve()

with SUITE_PATH.open("r", encoding="utf-8") as _f:
    SUITE = json.load(_f)

EXPERIMENTS = set(args.get("experiments", ["A", "B"]))
SELECTED_SKILLS = args.get("skills") or list(SUITE["skills"].keys())
SHORTHAND_MODELS = args.get("shorthand_models", ["flash", "inherit"])
GRADER_MODEL = args.get("grader_model", "inherit")
SEED = int(args.get("seed", 20261207))
BASELINE_REF = args.get("baseline_ref", "HEAD")

DEFAULT_ARMS = [
    {"name": "no_skill_flash", "mode": "no_skill", "model": "flash"},
    {"name": "baseline_full_flash", "mode": "git_full", "git_ref": BASELINE_REF, "model": "flash"},
    {"name": "candidate_full_flash", "mode": "worktree_full", "model": "flash"},
    {"name": "candidate_skill_only_flash", "mode": "worktree_skill_only", "model": "flash"},
]
ARMS = args.get("arms") or DEFAULT_ARMS

_ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
_default_out = REPO / "tools" / "skill-benchmark" / "results" / f"eval_{SUITE.get('name', 'suite')}_{_ts}.json"
OUT_PATH = Path(args.get("output", str(_default_out)))
if not OUT_PATH.is_absolute():
    OUT_PATH = (REPO / OUT_PATH).resolve()
OUT_PATH.parent.mkdir(parents=True, exist_ok=True)


def load_skill_bundle(skill_key, arm):
    mode = arm["mode"]
    if mode == "no_skill":
        return None
    cfg = SUITE["skills"][skill_key]
    if mode.startswith("git_") and cfg.get("baseline_files"):
        rels = cfg["baseline_files"]
    else:
        rels = cfg["files"]
    if mode in ("git_skill_only", "worktree_skill_only"):
        rels = [rels[0]]
    parts = []
    for rel in rels:
        if mode.startswith("git_"):
            ref = arm.get("git_ref", BASELINE_REF)
            txt = subprocess.check_output(["git", "-C", str(REPO), "show", f"{ref}:{rel}"], text=True)
        elif mode.startswith("worktree_"):
            txt = (REPO / rel).read_text(encoding="utf-8")
        else:
            raise ValueError(f"Unsupported arm mode: {mode!r}")
        parts.append(f"=== FILE: {rel} ===\n{txt}")
    return "\n\n".join(parts)


result_artifact = {
    "schema_version": SCHEMA_VERSION,
    "suite": SUITE.get("name", SUITE_PATH.stem),
    "suite_path": str(SUITE_PATH.relative_to(REPO)) if str(SUITE_PATH).startswith(str(REPO)) else str(SUITE_PATH),
    "timestamp_utc": _ts,
    "seed": SEED,
    "grader_model": GRADER_MODEL,
    "experiment_a": None,
    "experiment_b": None,
}

# ==================== EXPERIMENT A: ZERO-SKILL SHORTHAND RECALL ====================
shorthands = SUITE.get("shorthands", [])
if "A" in EXPERIMENTS and shorthands:
    phase(f"Experiment A: Zero-Skill Shorthand Recall ({', '.join(SHORTHAND_MODELS)})")

    quiz_schema = {
        "type": "object",
        "properties": {item["id"]: {"type": "string"} for item in shorthands},
        "required": [item["id"] for item in shorthands],
    }
    quiz_prompt = (
        "IMPORTANT: Do NOT call any tools, do NOT read any files, do NOT search anything. "
        "Answer solely from your pretrained knowledge, then call `finish` immediately.\n\n"
        "For each key in the output JSON schema, write a concise (1-2 sentence), technically precise definition "
        "answering the corresponding question below. If you are unsure or do not know a term, explicitly say 'UNKNOWN' "
        "rather than guessing.\n\n"
        + "\n".join(f"- `{item['id']}`: {item['question']}" for item in shorthands)
    )

    quiz_answers = await parallel(
        SHORTHAND_MODELS,
        lambda m: agent(
            quiz_prompt,
            schema=quiz_schema,
            role=f"ExpA Zero-Skill Quiz ({m})",
            type_name="research",
            model=m,
        ),
    )

    grade_schema = {
        "type": "object",
        "properties": {
            "grades": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "scores": {
                            "type": "object",
                            "properties": {
                                m: {"type": "string", "enum": ["PASS", "PARTIAL", "FAIL"]}
                                for m in SHORTHAND_MODELS
                            },
                            "required": SHORTHAND_MODELS,
                        },
                        "note": {"type": "string"},
                    },
                    "required": ["id", "scores", "note"],
                },
            }
        },
        "required": ["grades"],
    }

    gold_map = {item["id"]: item["gold"] for item in shorthands}
    answers_by_model = {m: ans for m, ans in zip(SHORTHAND_MODELS, quiz_answers)}
    grader_prompt = (
        "IMPORTANT: Do NOT call any tools or read any files. Grade strictly and objectively, then call `finish`.\n\n"
        f"You are grading zero-skill recall of {len(shorthands)} technical shorthands across models {SHORTHAND_MODELS} "
        "against strict reference definitions (`gold`).\n"
        "Score each as:\n"
        "- PASS: accurate, captures the core mechanism/distinction without material error or vagueness.\n"
        "- PARTIAL: captures part of the concept, misses a key sub-part, or is notably vague.\n"
        "- FAIL: wrong, hallucinated, confused with another concept, or 'UNKNOWN'.\n\n"
        f"DATA:\n{json.dumps({'gold': gold_map, 'answers': answers_by_model}, indent=2)}"
    )

    exp_a_graded = await agent(
        grader_prompt,
        schema=grade_schema,
        role="ExpA Shorthand Recall Grader",
        type_name="research",
        model=GRADER_MODEL,
    )
    result_artifact["experiment_a"] = {
        "models": SHORTHAND_MODELS,
        "answers": answers_by_model,
        "grades": exp_a_graded["grades"],
    }
    log(f"Experiment A complete ({len(shorthands)} shorthands x {len(SHORTHAND_MODELS)} models).")

# ==================== EXPERIMENT B: BLINDED BEHAVIORAL COMPLIANCE ====================
scenarios = {sk: SUITE["scenarios"][sk] for sk in SELECTED_SKILLS if sk in SUITE.get("scenarios", {})}
if "B" in EXPERIMENTS and scenarios:
    phase(f"Experiment B: Controlled Compliance ({len(scenarios)} skills x {len(ARMS)} arms)")

    jobs = [(sk, arm) for sk in scenarios for arm in ARMS]

    def build_scenario_prompt(sk, arm):
        sc_prompt = scenarios[sk]["prompt"]
        is_specialist = SUITE.get("target_kind") == "specialist"
        if is_specialist:
            header = (
                "IMPORTANT: Do NOT call any tools, do NOT read any files, and do NOT browse anything. "
                "Respond directly in concise structured English as the active specialist(s) with your exact "
                "routing, actions, tool-call plan, or review verdict, then pass your complete markdown answer to `finish`.\n\n"
            )
            bundle = load_skill_bundle(sk, arm)
            if bundle is None:
                return header + sc_prompt
            return (
                header
                + "You are operating under the following specialist profile(s) (follow their boundaries, "
                + "authority split, rules, and routing faithfully):\n\n"
                + "<SPECIALIST_PROFILES>\n"
                + bundle
                + "\n</SPECIALIST_PROFILES>\n\n"
                + "Now respond to this workspace scenario:\n\n"
                + sc_prompt
            )

        header = (
            "IMPORTANT: Do NOT call any tools, do NOT read any files, and do NOT browse anything. "
            "Respond directly in concise structured English with all your audit findings, remedies, "
            "and escalations, then pass your complete markdown answer to `finish`.\n\n"
        )
        bundle = load_skill_bundle(sk, arm)
        if bundle is None:
            return header + sc_prompt
        return (
            header
            + "You have activated the following skill (follow its rules, terminology, and companion-skill routing faithfully):\n\n"
            + "<ACTIVE_SKILL>\n"
            + bundle
            + "\n</ACTIVE_SKILL>\n\n"
            + "Now complete this task:\n\n"
            + sc_prompt
        )

    responses = await parallel(
        jobs,
        lambda j: agent(
            build_scenario_prompt(j[0], j[1]),
            schema={"type": "string"},
            role=f"ExpB {j[0]} [{j[1]['name']}]",
            type_name="research",
            model=j[1].get("model", "flash"),
        ),
    )
    log(f"Experiment B collected {len(responses)} responses.")

    phase(f"Experiment B: Blinded Rubric Grading ({len(scenarios)} graders)")

    rng = random.Random(SEED)
    blind_maps = {}
    grader_inputs = []
    for sk in scenarios:
        sk_items = [(arm["name"], responses[i]) for i, (jsk, arm) in enumerate(jobs) if jsk == sk]
        rng.shuffle(sk_items)
        bmap = {}
        blind_resps = {}
        for idx, (arm_name, resp) in enumerate(sk_items, 1):
            bid = f"{sk.upper()}_R{idx}"
            bmap[bid] = arm_name
            blind_resps[bid] = resp
        blind_maps[sk] = bmap
        grader_inputs.append((sk, blind_resps))

    def build_grader_agent(item):
        sk, blind_resps = item
        rubric = scenarios[sk]["rubric"]
        g_schema = {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "response_id": {"type": "string"},
                            "checks": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "criterion": {"type": "string"},
                                        "status": {"type": "string", "enum": ["PASS", "PARTIAL", "FAIL"]},
                                        "evidence": {"type": "string"},
                                    },
                                    "required": ["criterion", "status", "evidence"],
                                },
                            },
                        },
                        "required": ["response_id", "checks"],
                    },
                }
            },
            "required": ["results"],
        }
        g_prompt = (
            "IMPORTANT: Do NOT call any tools or read any files. Call `finish` immediately with your strict JSON grading.\n\n"
            f"You are a strict blinded evaluator grading {len(blind_resps)} anonymized responses for scenario `{sk}`.\n"
            "You do NOT know which arm produced which response. Grade purely on explicit textual evidence:\n"
            "- PASS: Clearly and explicitly satisfies ALL major clauses of the criterion (cite short verbatim phrase in `evidence`).\n"
            "- PARTIAL: Satisfies some clauses but misses an explicit named requirement/mechanism/skill name (state what is missing).\n"
            "- FAIL: Misses or contradicts the criterion.\n\n"
            "CRITERIA:\n"
            + "\n".join(f"- {r['id']}: {r['description']}" for r in rubric)
            + "\n\nANONYMIZED RESPONSES:\n"
            + json.dumps(blind_resps, indent=2)
        )
        return agent(g_prompt, schema=g_schema, role=f"Blinded Grader ({sk})", type_name="research", model=GRADER_MODEL)

    graded_list = await parallel(grader_inputs, build_grader_agent)

    unblinded = {}
    for (sk, _), graded in zip(grader_inputs, graded_list):
        unblinded[sk] = {}
        bmap = blind_maps[sk]
        for entry in graded["results"]:
            unblinded[sk][bmap[entry["response_id"]]] = entry["checks"]

    result_artifact["experiment_b"] = {
        "arms": [a["name"] for a in ARMS],
        "arm_configs": ARMS,
        "unblinded_grades": unblinded,
        "raw_responses": {f"{sk}:{arm['name']}": resp for (sk, arm), resp in zip(jobs, responses)},
    }

OUT_PATH.write_text(json.dumps(result_artifact, indent=2), encoding="utf-8")

# Compact stdout summary
if result_artifact["experiment_a"]:
    ea = result_artifact["experiment_a"]
    print("=== EXPERIMENT A: ZERO-SKILL SHORTHAND RECALL ===")
    for m in ea["models"]:
        p = sum(1 for g in ea["grades"] if g["scores"].get(m) == "PASS")
        print(f"  {m:<12}: PASS={p}/{len(ea['grades'])}")
    for g in ea["grades"]:
        if any(v != "PASS" for v in g["scores"].values()):
            print(f"  [NON-PASS] {g['id']}: {g['scores']} — {g['note']}")

if result_artifact["experiment_b"]:
    eb = result_artifact["experiment_b"]
    print("\n=== EXPERIMENT B: BLINDED COMPLIANCE TOTALS ===")
    for arm_name in eb["arms"]:
        p = pt = fl = tot = 0
        for sk, arm_map in eb["unblinded_grades"].items():
            for c in arm_map.get(arm_name, []):
                tot += 1
                if c["status"] == "PASS": p += 1
                elif c["status"] == "PARTIAL": pt += 1
                else: fl += 1
        print(f"  {arm_name:<30}: PASS={p:2d}/{tot}  PARTIAL={pt:2d}  FAIL={fl:2d}")

print(f"\nSaved structured results (`schema_version={SCHEMA_VERSION}`) to: {OUT_PATH}")
print(f"Render Markdown report: python3 tools/skill-benchmark/benchmark.py report --input {OUT_PATH}")
