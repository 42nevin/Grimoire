---
name: python-craft
description: "Write, package, typecheck, and audit modern Python (3.11+): uv project/PEP-723 script workflows, ruff/ty/pytest setup, mutable-default/late-binding/identity traps, and deserialization/subprocess/crypto safety."
---

# Python Craft

Ref: [Tooling, typing & Python sharp edges](references/tooling-typing-and-sharp-edges.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `xunit-test-patterns`, `change-review`, `defensive-code-assessment`.

## 1. `uv`, `pyproject.toml` & PEP 723 Workflows

- **Existing projects**: preserve tooling, layout, Python floor and lint policy unless changing them is in scope. **New `uv` workflow**: manage deps via `uv add`/`remove` and PEP 735 `[dependency-groups]` (`dev`/`lint`/`test`/`audit`—reserve `[project.optional-dependencies]` for published PyPI extras), commit `uv.lock`, and run via `uv run <cmd>` (no manual `.venv` activation or raw `pip install`). Use `uv run --with <pkg>` for ad-hoc tools and **PEP 723 `# /// script` inline metadata** (`requires-python`, `dependencies`) for standalone single-file scripts instead of loose `requirements.txt`.
- **New package example**: `src/<pkg>/`, `uv_build` when suitable; choose `requires-python` for supported runtimes. Match `[tool.ty.environment] python-version` to that floor, not `[tool.ty]`. Consider `ruff`, `ty`, `pytest` (`pytest-cov` / `hypothesis`), `pip-audit` and workflow checks as needed.

## 2. Language Semantics & Precision Footguns

- **Mutable defaults, class attrs & closures**: avoid unintended sharing via mutable defaults (`extra=[]`) and class attributes (`allowlist = []`)—use `None` sentinels or `field(default_factory=list)` / `self.` in `__init__`. Bind loop variables in closures (`lambda x=x: x` or `functools.partial`; note `for x in ...` leaks `x` into enclosing scope).
- **Identity, shadowing & numbers**: use `is`/`is not` strictly for `None`, booleans, and singletons—never `int`/`str` (`status is 200` can pass accidentally due to integer reuse). Never shadow stdlib module names (`random.py`, `types.py`, `email.py`, `logging.py`, `http.py`, `test.py`). Use `Decimal(str)` or integer minor units for money, and `math.isclose` over float `==`.

## 3. Security, Subprocess, Deserialization & Errors

- **Deserialization, code exec & format strings**: ban `eval`/`exec`/`compile`, untrusted `import_module`, `pickle.loads`/`marshal`/`shelve`, and unsafe `yaml.load` (use `yaml.safe_load` or `json.loads` + typed validation). Never call `.format()` on untrusted templates (`tpl.format(obj)` leaks `{0.__init__.__globals__...}` secrets).
- **Subprocess, paths & unpacking**: ban `shell=True` on interpolated inputs—pass argv lists `["cmd", arg]` with `check=True` and `timeout`. Enforce `Path.resolve().is_relative_to(base)` (+ `O_NOFOLLOW` on untrusted symlinks). Handle wrong arity: fixed `a, b, c = it` accepts iterators (CPython probes a fourth item for excess). Bound starred collection (`a, *rest = it` consumes the remainder); require a sequence only by contract.
- **Exceptions & crypto**: ban bare `except:` (catches `SystemExit`/`KeyboardInterrupt`) and silent `except Exception: pass` around auth/validation/I/O flushes; catch specific errors and chain `raise DomainError(...) from err`. Use `secrets` (`token_hex`/`token_bytes`/`token_urlsafe`, never `random`) and `hmac.compare_digest` (never `==`).
