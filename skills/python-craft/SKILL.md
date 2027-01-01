---
name: python-craft
description: "Write, package, typecheck, audit modern Python 3.11+: uv project/PEP-723 script workflows, ruff/ty/pytest setup, mutable-default/late-binding/identity traps, deserialization/subprocess/crypto safety."
---

# Python Craft

Ref: [Tooling, typing & Python sharp edges](references/tooling-typing-and-sharp-edges.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `verification-craft`, `change-review`, `defensive-code-assessment`.

## 1. `uv`, `pyproject.toml` & PEP 723 Workflows

- **Existing projects**: preserve tooling, layout, Python floor and lint policy unless in scope. **New `uv` workflow**: manage deps via `uv add`/`remove` and PEP 735 `[dependency-groups]` (`dev`/`lint`/`test`/`audit`; reserve `[project.optional-dependencies]` for PyPI extras), commit `uv.lock`, and run via `uv run <cmd>` (no manual `.venv`/raw `pip install`). Use `uv run --with <pkg>` for ad-hoc tools and **PEP 723 `# /// script` inline metadata** for standalone scripts over loose `requirements.txt`.
- **New package & lint preset**: `src/<pkg>/`, `uv_build`; match `[tool.ty.environment] python-version` to `requires-python`, not `[tool.ty]`. Consider `ruff`, `ty`, `pytest` (`pytest-cov`/`hypothesis`), and `pip-audit`. Run partial sharp-edge checks on demand via `ruff check --config skills/python-craft/assets/ruff-craft.toml <target>` ([assets/ruff-craft.toml](assets/ruff-craft.toml); manual review still required for uncovered rows in the reference; if `ruff` is unavailable, report unavailable—never claim clean).

## 2. Language Semantics & Precision Footguns

- **Mutable defaults, class attrs & closures**: avoid shared mutable defaults (`extra=[]`) and class attrs (`allowlist = []`)—use `None` sentinels or `field(default_factory=list)`/`self.` in `__init__`. Bind loop vars in closures (`lambda x=x: x` / `functools.partial`; `for x` leaks into enclosing scope).
- **Identity, shadowing & numbers**: use `is`/`is not` strictly for `None`/booleans/singletons—never `int`/`str` (`status is 200` passes accidentally via small-int reuse). Never shadow stdlib filenames (`random.py`, `types.py`, `email.py`, `logging.py`, `http.py`, `test.py`). Use `Decimal(str)` or integer minor units for money, and `math.isclose` over float `==`.

## 3. Security, Subprocess, Deserialization & Errors

- **Deserialization, code exec & format strings**: ban `eval`/`exec`/`compile`, untrusted `import_module`, `pickle.loads`/`marshal`/`shelve`, and unsafe `yaml.load` (use `yaml.safe_load` or `json.loads` + typed validation). Never call `.format()` on untrusted templates (`tpl.format(obj)` leaks `{0.__init__.__globals__...}`).
- **Subprocess, paths & unpacking**: ban `shell=True` on interpolated inputs—pass argv lists with `check=True` and `timeout`. Enforce `Path.resolve().is_relative_to(base)` (+ `O_NOFOLLOW` on untrusted symlinks). Fixed `a, b, c = it` accepts iterators (CPython probes item 4 for excess); bound starred collection (`a, *rest = it`) and require sequences only by contract.
- **Exceptions & crypto**: ban bare `except:` and silent `except Exception: pass` around auth/validation/I/O flushes; catch narrow errors and chain `raise DomainError(...) from err`. Use `secrets` (never `random`) and `hmac.compare_digest` (never `==`).
