#!/usr/bin/env python3
"""Zero-dependency stdlib validator for proof-guided-implementation JSON obligation ledgers.

Exit codes:
  0 — Gate PASS (zero contract, transition, budget, dependency, or Tier-2 violations)
  1 — Gate BLOCKED / contract violation
  2 — Missing, unreadable, or structurally malformed input ledger
"""

from __future__ import annotations

import argparse
from collections import deque
import json
import re
import sys
from pathlib import Path
from typing import Any

ALLOWED_CONCLUSIONS = frozenset(
    {"SUPPORTED", "CONDITIONAL", "DISPROVEN", "UNPROVEN", "UNSPECIFIED", "NOT_REVIEWED"}
)
ALLOWED_FRESHNESS = frozenset({"CURRENT", "STALE"})
ALLOWED_TIERS = frozenset({"REQUIRED", "ADVISORY"})
DEFAULT_REPAIR_CAP = 3

TESTED_BY_REF_RE = re.compile(r"\btested_by\b", re.IGNORECASE)


class MalformedInputError(Exception):
    """Raised when input files cannot be parsed or violate basic schema types."""


def _is_nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _is_int_not_bool(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_substantive_spec_change(val: Any) -> bool:
    if _is_nonempty_str(val):
        return True
    if isinstance(val, dict) and len(val) > 0:
        return any(_is_nonempty_str(v) for v in val.values())
    return False


def _load_ledger(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise MalformedInputError(f"{label} file not found: {path}")
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise MalformedInputError(f"cannot read {label} {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MalformedInputError(f"invalid JSON in {label} {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MalformedInputError(f"{label} root must be a JSON object")

    obligations = data.get("obligations")
    if not isinstance(obligations, list) or len(obligations) == 0:
        raise MalformedInputError(f"{label} must contain a non-empty 'obligations' list")

    seen_ids: set[str] = set()
    for idx, ob in enumerate(obligations):
        if not isinstance(ob, dict):
            raise MalformedInputError(f"{label}.obligations[{idx}] must be a JSON object")
        oid = ob.get("id")
        if not _is_nonempty_str(oid):
            raise MalformedInputError(f"{label}.obligations[{idx}].id must be a non-empty string")
        if oid in seen_ids:
            raise MalformedInputError(f"{label} has duplicate obligation id: {oid!r}")
        seen_ids.add(oid)

        for list_field in ("dependencies", "tested_by", "assumptions", "open_counterexamples", "closed_counterexamples"):
            val = ob.get(list_field)
            if val is not None and not isinstance(val, list):
                raise MalformedInputError(
                    f"{label}.obligations[{oid!r}].{list_field} must be a list when present"
                )
        for str_list_field in ("dependencies", "tested_by"):
            val = ob.get(str_list_field)
            if val is not None:
                for item_idx, item in enumerate(val):
                    if not _is_nonempty_str(item):
                        raise MalformedInputError(
                            f"{label}.obligations[{oid!r}].{str_list_field}[{item_idx}] must be a non-empty string"
                        )
        if "affected" in ob and not isinstance(ob["affected"], bool):
            raise MalformedInputError(f"{label}.obligations[{oid!r}].affected must be a boolean")
        if "repair_attempts" in ob and (not _is_int_not_bool(ob["repair_attempts"]) or ob["repair_attempts"] < 0):
            raise MalformedInputError(
                f"{label}.obligations[{oid!r}].repair_attempts must be a non-negative integer"
            )

    if "max_repair_attempts" in data:
        mra = data["max_repair_attempts"]
        if not _is_int_not_bool(mra) or mra < 1:
            raise MalformedInputError(f"{label}.max_repair_attempts must be a positive integer")
    if "repair_attempts" in data:
        ra = data["repair_attempts"]
        if not isinstance(ra, dict):
            raise MalformedInputError(f"{label}.repair_attempts must be an object mapping keys to ints")
        for k, v in ra.items():
            if not _is_nonempty_str(k) or not _is_int_not_bool(v) or v < 0:
                raise MalformedInputError(
                    f"{label}.repair_attempts[{k!r}] must map a non-empty key to a non-negative integer"
                )
    if "approved_removed_obligations" in data:
        aro = data["approved_removed_obligations"]
        if not isinstance(aro, list) or not all(_is_nonempty_str(x) for x in aro):
            raise MalformedInputError(
                f"{label}.approved_removed_obligations must be a list of non-empty strings"
            )

    return data


def _extract_cx_id(cx: Any, idx: int) -> str:
    if isinstance(cx, str) and cx.strip():
        return cx.strip()
    if isinstance(cx, dict) and _is_nonempty_str(cx.get("id")):
        return str(cx["id"]).strip()
    return f"__unnamed_{idx}"


def _open_cx_map(ob: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for idx, cx in enumerate(ob.get("open_counterexamples") or []):
        out[_extract_cx_id(cx, idx)] = cx
    return out


def _valid_closed_cx_ids(ob: dict[str, Any], violations: list[str]) -> set[str]:
    oid = ob["id"]
    closed_ids: set[str] = set()
    for idx, entry in enumerate(ob.get("closed_counterexamples") or []):
        if not isinstance(entry, dict) or not _is_nonempty_str(entry.get("id")):
            violations.append(f"{oid}: closed_counterexamples[{idx}] missing valid 'id'")
            continue
        cid = str(entry["id"]).strip()
        cb = entry.get("closed_by")
        if not isinstance(cb, dict):
            violations.append(f"{oid}: closed counterexample {cid!r} missing 'closed_by' object")
            continue
        has_rev = _is_nonempty_str(cb.get("rev"))
        has_oracle = _is_nonempty_str(cb.get("oracle_test"))
        if not has_rev or not has_oracle:
            violations.append(
                f"{oid}: closed counterexample {cid!r} must provide non-empty closed_by.rev and closed_by.oracle_test"
            )
            continue
        closed_ids.add(cid)
    return closed_ids


def _inspect_assumptions(ob: dict[str, Any], violations: list[str]) -> bool:
    """Validate assumption entries and return True if any unverified material assumption exists."""
    oid = ob["id"]
    has_unverified = False
    for idx, item in enumerate(ob.get("assumptions") or []):
        if item is None:
            violations.append(f"{oid}: assumptions[{idx}] must not be null")
            has_unverified = True
        elif isinstance(item, dict):
            if not any(_is_nonempty_str(item.get(k)) for k in ("statement", "text", "description", "assumption")):
                violations.append(f"{oid}: assumptions[{idx}] object missing non-empty statement/description")
                has_unverified = True
            is_material = item.get("material") is not False
            is_verified = item.get("verified") is True
            if is_material and not is_verified:
                has_unverified = True
        elif _is_nonempty_str(item):
            # Bare string assumption without explicit verified=true is an unverified material assumption.
            has_unverified = True
        else:
            violations.append(f"{oid}: assumptions[{idx}] must be a non-empty string or assumption object")
            has_unverified = True
    return has_unverified


def _cites_test_entry(text: str, tested_by_set: set[str]) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.lower() in ("test", "tests", "tested_by") or TESTED_BY_REF_RE.search(stripped):
        return True
    if stripped in tested_by_set:
        return True
    for entry in tested_by_set:
        if re.search(r"(?<![A-Za-z0-9_])" + re.escape(entry) + r"(?![A-Za-z0-9_])", stripped):
            return True
    return False


def _json_equal(a: Any, b: Any) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return a == b


def _check_witness_append_only(
    oid: str,
    cid: str,
    field_path: str,
    prev_val: Any,
    cur_val: Any,
    violations: list[str],
) -> None:
    if isinstance(prev_val, list):
        if (
            not isinstance(cur_val, list)
            or len(cur_val) < len(prev_val)
            or not all(_json_equal(p, c) for p, c in zip(prev_val, cur_val[: len(prev_val)]))
        ):
            violations.append(
                f"{oid}: open counterexample {cid!r} witness list {field_path!r} must be append-only "
                "(prior entries cannot be shortened or replaced)"
            )
    elif isinstance(prev_val, dict):
        if not isinstance(cur_val, dict):
            violations.append(
                f"{oid}: open counterexample {cid!r} witness object {field_path!r} lost structured mapping"
            )
            return
        for k, pv in prev_val.items():
            sub_path = f"{field_path}.{k}"
            if k not in cur_val:
                violations.append(
                    f"{oid}: open counterexample {cid!r} dropped witness field {sub_path!r}"
                )
            else:
                _check_witness_append_only(oid, cid, sub_path, pv, cur_val[k], violations)
    else:
        if not _json_equal(prev_val, cur_val):
            violations.append(
                f"{oid}: open counterexample {cid!r} mutated witness field {field_path!r}"
            )


def _detect_dep_cycle(by_id: dict[str, dict[str, Any]]) -> list[str] | None:
    """Iterative 3-color DFS cycle detector (safe for arbitrarily deep acyclic chains)."""
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    for start in by_id:
        if color.get(start, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = [start]
        color[start] = 1
        while stack:
            node, idx = stack[-1]
            deps = by_id[node].get("dependencies") or []
            if idx < len(deps):
                stack[-1] = (node, idx + 1)
                dep = deps[idx]
                if not isinstance(dep, str) or dep not in by_id:
                    continue
                st = color.get(dep, 0)
                if st == 1:
                    pos = path.index(dep)
                    return path[pos:] + [dep]
                if st == 0:
                    color[dep] = 1
                    path.append(dep)
                    stack.append((dep, 0))
            else:
                color[node] = 2
                stack.pop()
                path.pop()
    return None


def _propagate_bad_dependencies(
    by_id: dict[str, dict[str, Any]],
) -> tuple[dict[str, str], dict[str, str]]:
    """Iterative O(V+E) reverse-BFS finding a transitive STALE or non-SUPPORTED dependency for each node."""
    dependents: dict[str, list[str]] = {oid: [] for oid in by_id}
    for oid, ob in by_id.items():
        for dep in ob.get("dependencies") or []:
            if isinstance(dep, str) and dep in by_id:
                dependents[dep].append(oid)

    stale_dep_of: dict[str, str] = {}
    q_stale: deque[tuple[str, str]] = deque()
    for oid, ob in by_id.items():
        if ob.get("freshness") == "STALE":
            for parent in dependents[oid]:
                if parent not in stale_dep_of:
                    stale_dep_of[parent] = oid
                    q_stale.append((parent, oid))
    while q_stale:
        cur, origin = q_stale.popleft()
        for parent in dependents[cur]:
            if parent not in stale_dep_of:
                stale_dep_of[parent] = origin
                q_stale.append((parent, origin))

    unsup_dep_of: dict[str, str] = {}
    q_unsup: deque[tuple[str, str]] = deque()
    for oid, ob in by_id.items():
        if ob.get("conclusion") != "SUPPORTED":
            for parent in dependents[oid]:
                if parent not in unsup_dep_of:
                    unsup_dep_of[parent] = oid
                    q_unsup.append((parent, oid))
    while q_unsup:
        cur, origin = q_unsup.popleft()
        for parent in dependents[cur]:
            if parent not in unsup_dep_of:
                unsup_dep_of[parent] = origin
                q_unsup.append((parent, origin))

    return stale_dep_of, unsup_dep_of


def _lineage_keys(ob: dict[str, Any]) -> list[str]:
    keys: list[str] = [str(ob["id"])]
    for field in ("lineage_key", "previous_id", "split_from", "task_key"):
        val = ob.get(field)
        if _is_nonempty_str(val):
            keys.append(str(val).strip())
        elif isinstance(val, list):
            for item in val:
                if _is_nonempty_str(item):
                    keys.append(str(item).strip())
    return list(dict.fromkeys(keys))


def _effective_attempts(ob: dict[str, Any], top_attempts: dict[str, int]) -> int:
    best = int(ob.get("repair_attempts", 0))
    for k in _lineage_keys(ob):
        if k in top_attempts:
            best = max(best, int(top_attempts[k]))
    return best


def _validate_tier2(ob: dict[str, Any], violations: list[str]) -> None:
    oid = ob["id"]
    tier2_val = ob.get("tier2")
    formal_claimed_val = ob.get("formal_verification_claimed")
    formal_tier_val = ob.get("formal_tier")

    if "tier2" in ob and not isinstance(tier2_val, bool):
        violations.append(f"{oid}: 'tier2' must be a strict boolean (got {tier2_val!r})")
    if "formal_verification_claimed" in ob and not isinstance(formal_claimed_val, bool):
        violations.append(
            f"{oid}: 'formal_verification_claimed' must be a strict boolean (got {formal_claimed_val!r})"
        )
    if "formal_tier" in ob and (not _is_int_not_bool(formal_tier_val) or formal_tier_val not in (0, 1, 2)):
        violations.append(f"{oid}: 'formal_tier' must be an integer in {{0, 1, 2}} (got {formal_tier_val!r})")

    is_tier2 = tier2_val is True or formal_tier_val == 2 or formal_claimed_val is True
    if not is_tier2:
        return
    sr = ob.get("solver_run")
    if not isinstance(sr, dict):
        violations.append(f"{oid}: Tier-2 claim requires 'solver_run' evidence object (or mark unexecuted)")
        return
    if sr.get("executed") is not True:
        violations.append(f"{oid}: Tier-2 solver_run.executed is not true (cannot claim formal verification)")
    if not _is_nonempty_str(sr.get("solver")):
        violations.append(f"{oid}: Tier-2 solver_run missing non-empty 'solver' identifier")
    if not _is_nonempty_str(sr.get("bounds_or_scope")):
        violations.append(f"{oid}: Tier-2 solver_run missing explicit 'bounds_or_scope' caveat")
    if sr.get("status") != "PASSED":
        violations.append(f"{oid}: Tier-2 solver_run.status must be 'PASSED' (got {sr.get('status')!r})")
    nv = sr.get("non_vacuity")
    if not isinstance(nv, dict):
        violations.append(f"{oid}: Tier-2 solver_run missing 'non_vacuity' verification record")
    else:
        for req_flag in ("all_actions_exercised", "reachable_success", "seeded_fault_failed"):
            if nv.get(req_flag) is not True:
                violations.append(f"{oid}: Tier-2 non_vacuity.{req_flag} must be true")


def validate_ledger(
    cur_data: dict[str, Any],
    *,
    prev_data: dict[str, Any] | None = None,
    cli_max_attempts: int | None = None,
) -> dict[str, Any]:
    violations: list[str] = []
    obligations: list[dict[str, Any]] = cur_data["obligations"]
    by_id: dict[str, dict[str, Any]] = {ob["id"]: ob for ob in obligations}

    # Repair cap: default 3; tighter role/gate/prior caps win; never loosen above default 3 or prior cap.
    raw_cur_cap = cur_data.get("max_repair_attempts")
    ledger_cap = int(raw_cur_cap) if raw_cur_cap is not None else DEFAULT_REPAIR_CAP
    if ledger_cap > DEFAULT_REPAIR_CAP:
        violations.append(
            f"max_repair_attempts={ledger_cap} exceeds default cap={DEFAULT_REPAIR_CAP} "
            "without external authorization"
        )
    effective_cap = min(DEFAULT_REPAIR_CAP, ledger_cap)
    if prev_data is not None:
        prev_cap = int(prev_data.get("max_repair_attempts", DEFAULT_REPAIR_CAP))
        if prev_cap < DEFAULT_REPAIR_CAP and raw_cur_cap is None:
            violations.append(
                f"max_repair_attempts omitted across handoff while previous ledger carried tighter cap={prev_cap}; "
                "persist max_repair_attempts explicitly so subsequent handoffs cannot loosen it"
            )
        elif raw_cur_cap is not None and ledger_cap > prev_cap:
            violations.append(
                f"max_repair_attempts loosened across handoff ({prev_cap} -> {ledger_cap}); "
                "tighter prior cap remains binding"
            )
        effective_cap = min(effective_cap, prev_cap)
    if cli_max_attempts is not None:
        effective_cap = min(effective_cap, cli_max_attempts)

    cur_top_attempts: dict[str, int] = dict(cur_data.get("repair_attempts") or {})

    # 1. Per-obligation structural/enum/law checks
    closed_by_id: dict[str, set[str]] = {}
    unverified_assump_by_id: dict[str, bool] = {}

    for ob in obligations:
        oid = ob["id"]
        tier = ob.get("tier")
        conclusion = ob.get("conclusion")
        freshness = ob.get("freshness")

        if not isinstance(tier, str) or tier not in ALLOWED_TIERS:
            violations.append(f"{oid}: invalid tier {tier!r} (allowed: {sorted(ALLOWED_TIERS)})")
        if not isinstance(conclusion, str) or conclusion not in ALLOWED_CONCLUSIONS:
            violations.append(
                f"{oid}: invalid conclusion {conclusion!r} (allowed: {sorted(ALLOWED_CONCLUSIONS)})"
            )
        if not isinstance(freshness, str) or freshness not in ALLOWED_FRESHNESS:
            violations.append(
                f"{oid}: invalid freshness {freshness!r} (allowed: {sorted(ALLOWED_FRESHNESS)})"
            )

        # Required provenance fields: source_contract always required; code_ref required for evaluated obligations
        if not _is_nonempty_str(ob.get("source_contract")):
            violations.append(f"{oid}: missing non-empty 'source_contract' reference")
        if "code_ref" in ob and not _is_nonempty_str(ob.get("code_ref")):
            violations.append(f"{oid}: 'code_ref' must be a non-empty string when present")
        elif conclusion in ("SUPPORTED", "CONDITIONAL", "DISPROVEN") and not _is_nonempty_str(ob.get("code_ref")):
            violations.append(f"{oid}: {conclusion} obligation requires non-empty 'code_ref'")

        # Init rule: NOT_REVIEWED must be STALE
        if conclusion == "NOT_REVIEWED" and freshness != "STALE":
            violations.append(f"{oid}: NOT_REVIEWED obligation must have freshness='STALE' (got {freshness!r})")

        # Law 1: proof support never cites tested_by or test identifiers; SUPPORTED needs code-grounded argument
        arg = ob.get("argument")
        support_sources = ob.get("proof_support")
        support_source = ob.get("support_source")
        tested_by_set = {t.strip() for t in (ob.get("tested_by") or []) if isinstance(t, str) and t.strip()}

        if isinstance(arg, str) and _cites_test_entry(arg, tested_by_set):
            violations.append(f"{oid}: Law 1 violation — proof argument cites tests/tested_by as proof support")
        if support_source is not None:
            if not isinstance(support_source, str) or _cites_test_entry(support_source, tested_by_set):
                violations.append(f"{oid}: Law 1 violation — support_source cannot be tests/tested_by")
        if support_sources is not None:
            if isinstance(support_sources, str):
                if _cites_test_entry(support_sources, tested_by_set):
                    violations.append(f"{oid}: Law 1 violation — proof_support cannot cite tests/tested_by")
            elif isinstance(support_sources, list):
                for s_idx, s in enumerate(support_sources):
                    if not _is_nonempty_str(s):
                        violations.append(f"{oid}: proof_support[{s_idx}] must be a non-empty string")
                    elif _cites_test_entry(s, tested_by_set):
                        violations.append(f"{oid}: Law 1 violation — proof_support cannot cite tests/tested_by")
            else:
                violations.append(f"{oid}: proof_support must be a list of strings (got {type(support_sources).__name__})")

        if conclusion == "SUPPORTED" and not _is_nonempty_str(arg):
            violations.append(f"{oid}: SUPPORTED obligation requires a non-empty code-grounded 'argument'")

        # Counterexample closure integrity
        closed_by_id[oid] = _valid_closed_cx_ids(ob, violations)
        open_cxs = ob.get("open_counterexamples") or []
        for cx_idx, cx in enumerate(open_cxs):
            if cx is None or (isinstance(cx, str) and not cx.strip()):
                violations.append(f"{oid}: open_counterexamples[{cx_idx}] must not be null or empty")
            elif isinstance(cx, dict) and not _is_nonempty_str(cx.get("id")):
                violations.append(f"{oid}: open_counterexamples[{cx_idx}] object missing non-empty 'id'")
            elif not isinstance(cx, (str, dict)):
                violations.append(f"{oid}: open_counterexamples[{cx_idx}] must be a non-empty string or object")
        if open_cxs and conclusion in ("SUPPORTED", "CONDITIONAL"):
            violations.append(
                f"{oid}: cannot be {conclusion} while {len(open_cxs)} open_counterexamples remain"
            )
        if conclusion == "DISPROVEN" and not open_cxs:
            violations.append(f"{oid}: DISPROVEN obligation must retain at least one recorded open_counterexamples entry")

        # Assumptions validation (reject null/empty entries; unverified material assumptions block SUPPORTED)
        has_unverified = _inspect_assumptions(ob, violations)
        unverified_assump_by_id[oid] = has_unverified
        if has_unverified and conclusion == "SUPPORTED":
            violations.append(f"{oid}: unverified material assumption precludes SUPPORTED (use CONDITIONAL)")

        # Explicit silent downgrade marker without substantive approved_spec_change
        if ob.get("downgraded_from") == "REQUIRED" and tier == "ADVISORY":
            if not _is_substantive_spec_change(ob.get("approved_spec_change")):
                violations.append(
                    f"{oid}: REQUIRED -> ADVISORY downgrade requires substantive non-empty 'approved_spec_change'"
                )

        # Dependencies must exist
        for dep in ob.get("dependencies") or []:
            if not _is_nonempty_str(dep) or dep not in by_id:
                violations.append(f"{oid}: dependency {dep!r} not found in ledger")

        # Repair budget cap
        attempts = _effective_attempts(ob, cur_top_attempts)
        if attempts > effective_cap:
            violations.append(
                f"{oid}: repair_attempts={attempts} exceeds cap={effective_cap} (STOP and escalate)"
            )

        # Tier-2 formal verification checks
        _validate_tier2(ob, violations)

    # Check top-level repair_attempts dict against cap as well
    for key, cnt in cur_top_attempts.items():
        if cnt > effective_cap:
            violations.append(f"repair_attempts[{key!r}]={cnt} exceeds cap={effective_cap} (STOP and escalate)")

    # 2. Iterative dependency cycle & O(V+E) transitive STALE / non-SUPPORTED checks
    cyc = _detect_dep_cycle(by_id)
    if cyc is not None:
        violations.append(f"dependency cycle detected: {' -> '.join(cyc)}")

    stale_dep_of, unsup_dep_of = _propagate_bad_dependencies(by_id)
    for ob in obligations:
        oid = ob["id"]
        if oid in stale_dep_of and ob.get("freshness") == "CURRENT":
            violations.append(
                f"{oid}: freshness='CURRENT' invalid because transitive dependency is STALE: {stale_dep_of[oid]}"
            )
        if oid in unsup_dep_of and ob.get("conclusion") == "SUPPORTED" and ob.get("freshness") == "CURRENT":
            violations.append(
                f"{oid}: cannot be SUPPORTED+CURRENT while transitive dependency is not SUPPORTED: {unsup_dep_of[oid]}"
            )

    # 3. Transition invariants against --previous ledger
    if prev_data is not None:
        prev_obs: list[dict[str, Any]] = prev_data["obligations"]
        prev_by_id: dict[str, dict[str, Any]] = {ob["id"]: ob for ob in prev_obs}
        prev_top_attempts: dict[str, int] = dict(prev_data.get("repair_attempts") or {})

        prev_max_by_key: dict[str, int] = dict(prev_top_attempts)
        for pob in prev_obs:
            p_att = _effective_attempts(pob, prev_top_attempts)
            for k in _lineage_keys(pob):
                prev_max_by_key[k] = max(prev_max_by_key.get(k, 0), p_att)

        matched_prev_ids: set[str] = set()
        for ob in obligations:
            oid = ob["id"]
            ancestors: list[dict[str, Any]] = []
            if oid in prev_by_id:
                ancestors.append(prev_by_id[oid])
                matched_prev_ids.add(oid)
            for link_field in ("previous_id", "split_from"):
                lv = ob.get(link_field)
                links = [lv] if _is_nonempty_str(lv) else (lv if isinstance(lv, list) else [])
                for l_id in links:
                    if _is_nonempty_str(l_id) and l_id in prev_by_id and prev_by_id[l_id] not in ancestors:
                        ancestors.append(prev_by_id[l_id])
                        matched_prev_ids.add(l_id)

            # Budget monotonicity across id / rename / split / lineage_key
            cur_att = _effective_attempts(ob, cur_top_attempts)
            prev_att = max((prev_max_by_key.get(k, 0) for k in _lineage_keys(ob)), default=0)
            for anc in ancestors:
                prev_att = max(prev_att, _effective_attempts(anc, prev_top_attempts))
            if cur_att < prev_att:
                violations.append(
                    f"{oid}: repair_attempts decreased across transition ({prev_att} -> {cur_att}); "
                    "renames/splits cannot reset repair budget"
                )

            cur_open_map = _open_cx_map(ob)
            cur_open_ids = set(cur_open_map.keys())
            cur_closed_ids = closed_by_id[oid]

            for anc in ancestors:
                aid = anc["id"]
                prev_open_map = _open_cx_map(anc)
                prev_open_ids = set(prev_open_map.keys())

                # open_counterexamples append-only unless properly closed with rev + oracle_test
                dropped_cxs = sorted(prev_open_ids - cur_open_ids - cur_closed_ids)
                if dropped_cxs:
                    violations.append(
                        f"{oid}: open_counterexamples cleared without valid closed_by (rev + oracle_test): "
                        + ", ".join(dropped_cxs)
                    )

                # Live witness content (all prior scalar/numeric/list/dict fields) must be append-only
                for cid in sorted(prev_open_ids & cur_open_ids):
                    prev_cx = prev_open_map[cid]
                    cur_cx = cur_open_map[cid]
                    if isinstance(prev_cx, dict):
                        if not isinstance(cur_cx, dict):
                            violations.append(
                                f"{oid}: open counterexample {cid!r} lost structured witness details"
                            )
                        else:
                            for fk, fv in prev_cx.items():
                                if fk == "id":
                                    continue
                                if fk not in cur_cx:
                                    violations.append(
                                        f"{oid}: open counterexample {cid!r} dropped witness field {fk!r}"
                                    )
                                else:
                                    _check_witness_append_only(oid, cid, fk, fv, cur_cx[fk], violations)
                    elif isinstance(prev_cx, str):
                        if isinstance(cur_cx, str) and cur_cx.strip() != prev_cx.strip():
                            violations.append(
                                f"{oid}: open counterexample {cid!r} mutated witness string"
                            )

                # DISPROVEN never reset across ANY state (incl. CONDITIONAL, NOT_REVIEWED, UNPROVEN,
                # UNSPECIFIED, or STALE / affected=false) unless all prior CXs are validly closed
                if anc.get("conclusion") == "DISPROVEN":
                    cur_conc = ob.get("conclusion")
                    unclosed_prior = prev_open_ids - cur_closed_ids
                    if cur_conc in ("NOT_REVIEWED", "UNPROVEN", "UNSPECIFIED"):
                        violations.append(
                            f"{oid}: DISPROVEN obligation (from {aid!r}) cannot be reset to {cur_conc!r}"
                        )
                    elif cur_conc != "DISPROVEN" and (unclosed_prior or cur_open_ids or not prev_open_ids):
                        violations.append(
                            f"{oid}: DISPROVEN obligation (from {aid!r}) cannot change to {cur_conc!r} "
                            "while counterexample(s) remain unclosed"
                        )

                # REQUIRED -> ADVISORY requires substantive approved_spec_change
                if anc.get("tier") == "REQUIRED" and ob.get("tier") == "ADVISORY":
                    if not _is_substantive_spec_change(ob.get("approved_spec_change")):
                        violations.append(
                            f"{oid}: REQUIRED -> ADVISORY downgrade (from {aid!r}) requires substantive 'approved_spec_change'"
                        )

        # Previous REQUIRED obligations or ANY obligation with open counterexamples cannot vanish silently
        removed_approved = set(cur_data.get("approved_removed_obligations") or [])
        for pob in prev_obs:
            pid = pob["id"]
            if pid in matched_prev_ids:
                continue
            p_open = pob.get("open_counterexamples") or []
            if p_open:
                violations.append(
                    f"{pid}: previous {pob.get('tier')} obligation with {len(p_open)} open counterexample(s) "
                    "cannot be dropped without closing counterexamples"
                )
            elif pob.get("tier") == "REQUIRED" and pid not in removed_approved:
                violations.append(
                    f"{pid}: previous REQUIRED obligation dropped without approved_removed_obligations record"
                )

    # 4. Correctness Gate check on all affected REQUIRED obligations
    gate_failures: list[str] = []
    affected_required_count = 0
    for ob in obligations:
        oid = ob["id"]
        is_affected = ob.get("affected", True) is True
        if not is_affected:
            continue
        if ob.get("tier") == "REQUIRED":
            affected_required_count += 1
            if ob.get("conclusion") != "SUPPORTED" or ob.get("freshness") != "CURRENT":
                gate_failures.append(
                    f"{oid}: REQUIRED obligation is {ob.get('conclusion')}/{ob.get('freshness')} "
                    "(gate requires SUPPORTED/CURRENT)"
                )
            open_cxs = ob.get("open_counterexamples") or []
            if open_cxs:
                gate_failures.append(f"{oid}: REQUIRED obligation has {len(open_cxs)} open counterexample(s)")
            if unverified_assump_by_id.get(oid, False):
                gate_failures.append(f"{oid}: REQUIRED obligation has unverified material assumption(s)")

    all_issues = violations + gate_failures
    passed = len(all_issues) == 0
    return {
        "passed": passed,
        "verdict": "PASS" if passed else "BLOCKED",
        "obligation_count": len(obligations),
        "affected_required_count": affected_required_count,
        "effective_repair_cap": effective_cap,
        "violations": violations,
        "gate_failures": gate_failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate proof-guided-implementation JSON obligation ledgers and transitions."
    )
    parser.add_argument("ledger_pos", nargs="?", help="Path to current JSON obligation ledger")
    parser.add_argument("--ledger", dest="ledger_opt", help="Path to current JSON obligation ledger")
    parser.add_argument("--previous", dest="previous", help="Optional previous JSON ledger for transition checks")
    parser.add_argument("--max-attempts", type=int, default=None, help="Tighter repair attempt cap (default 3)")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.ledger_pos and args.ledger_opt:
        msg = "error: pass ledger path either positionally or via --ledger, not both"
        print(json.dumps({"passed": False, "error": msg}) if args.json else msg, file=sys.stderr)
        return 2
    ledger_raw = args.ledger_pos or args.ledger_opt
    if not ledger_raw:
        msg = "error: missing obligation ledger path (gate remains BLOCKED without a structured ledger)"
        print(json.dumps({"passed": False, "error": msg}) if args.json else msg, file=sys.stderr)
        return 2
    if args.max_attempts is not None and args.max_attempts < 1:
        msg = "error: --max-attempts must be >= 1"
        print(json.dumps({"passed": False, "error": msg}) if args.json else msg, file=sys.stderr)
        return 2

    try:
        cur_data = _load_ledger(Path(ledger_raw), "ledger")
        prev_data = _load_ledger(Path(args.previous), "previous") if args.previous else None
    except MalformedInputError as exc:
        msg = f"error: {exc}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else msg, file=sys.stderr)
        return 2

    result = validate_ledger(cur_data, prev_data=prev_data, cli_max_attempts=args.max_attempts)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(
            f"Verdict: {result['verdict']} "
            f"(obligations={result['obligation_count']}, affected_required={result['affected_required_count']}, "
            f"cap={result['effective_repair_cap']})"
        )
        for v in result["violations"]:
            print(f"  VIOLATION: {v}")
        for g in result["gate_failures"]:
            print(f"  GATE: {g}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
