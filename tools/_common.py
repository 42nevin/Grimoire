"""Shared repository discovery and strict JSON parsing helpers for Grimoire tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def reject_json_constant(_value: str) -> Any:
    raise ValueError("non-JSON numeric constant")


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def strict_json(raw: str | bytes) -> Any:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return json.loads(
        text,
        parse_constant=reject_json_constant,
        object_pairs_hook=unique_json_object,
    )


def load_strict_json(path: Path) -> dict[str, Any]:
    data = strict_json(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected top-level JSON object")
    return data


def discover_repo_root(
    explicit: str | None = None,
    *,
    anchor: Path | str | None = None,
    allow_cwd: bool = True,
) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    here = Path(anchor or __file__).resolve()
    candidates = [here, *here.parents] if here.is_dir() else [here.parent, *here.parents]
    for p in candidates:
        if (p / "skills").is_dir() and (p / "specialists").is_dir():
            return p
    if not allow_cwd:
        raise RuntimeError("locate this script in a Grimoire checkout or pass --repo")
    return Path.cwd().resolve()
