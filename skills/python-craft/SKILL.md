---
name: python-craft
description: "Write, package, typecheck, and audit modern Python (3.11+): uv project/PEP-723 script workflows, ruff/ty/pytest configuration, mutable-default and late-binding traps, and deserialization/subprocess/crypto security."
---

# Python Craft

Self-maintained modern Python (3.11+) tooling, language semantics, and security synthesis. Ref: [Tooling, typing & Python sharp edges](references/tooling-typing-and-sharp-edges.md). Companions: `first-principles-axiomatic-design` (architecture), `implementation-craft` (FCIS/cutovers), `xunit-test-patterns` (pytest/Hypothesis seams), `change-review` (PR diffs), `defensive-code-assessment` (security audits).

## 1. Modern Tooling, `pyproject.toml` & PEP 723 Scripts

- **`uv`-first workflow (respecting explicit legacy constraints)**: manage project dependencies via `uv add <pkg>` / `uv remove <pkg>` and PEP 735 `[dependency-groups]` (`dev`, `lint`, `test`, `audit`—not `[project.optional-dependencies]` for internal dev tools), commit `uv.lock`, and execute commands via `uv run <cmd>` (never require manual `source .venv/bin/activate` or raw `pip install`). Use `uv run --with <pkg> <cmd>` for one-off invocations outside project dependencies, and use **PEP 723 inline `# /// script` metadata** (`requires-python`, `dependencies`) for standalone single-file scripts instead of loose `requirements.txt` files.
- **Layout, linting, typing & audit**: prefer `src/<package>/` layout (`requires-python = ">=3.11"`, `uv_build` backend unless native/custom build hooks require otherwise). Pair `ruff` (`ruff format` + `[tool.ruff.lint] select = ["ALL"]` with explicit narrow `ignore`s) with fast strict type checking (`ty` configured under `[tool.ty.environment]` + `[tool.ty.terminal] error-on-warning = true` + `[tool.ty.rules]`, or the repo's mandated `pyright`/`mypy` config), `pytest` (`pytest-cov` / `hypothesis` for algebraic roundtrips), and `pip-audit` + workflow linters (`actionlint` / `zizmor`) in CI.

## 2. Python Semantics, State & Precision Footguns

- **No mutable defaults or shared mutable class attributes**: Python evaluates default parameters once at `def` time and shares class attributes across every instance. Never write `def f(items: list[str] = [])` or `class User: roles: list[str] = []`—use `None` sentinels initialized inside the function body or `dataclasses.field(default_factory=list)` / `__init__` attributes.
- **Late-binding closures & loop variable persistence**: closures inside loops capture the variable cell by reference, not its iteration value (`[lambda: i for i in range(3)]` yields `[2, 2, 2]`)—bind default arguments (`lambda i=i: i`) or `functools.partial`. Remember `for item in items:` leaves `item` bound in the enclosing function scope after the loop.
- **Identity vs. equality, shadowing & numeric precision**: reserve `is` / `is not` strictly for `None`, `True`, `False`, and explicit `object()` singletons—never compare integers or strings with `is` (CPython's `[-5, 256]` small-int cache and string interning mask bugs in small tests). Never name local modules after stdlib packages (`random.py`, `types.py`, `email.py`, `logging.py`, `http.py`, `test.py`). Use `decimal.Decimal` (from string literals) or integer minor units for money/fixed-point quantities, and `math.isclose` instead of `==` on floats (noting `float(10**20) == float(10**20 + 1)` silently loses integer precision).

## 3. Security, Subprocess, Deserialization & Error Discipline

- **Code execution, deserialization & format-string traversal**: ban `eval`, `exec`, `compile`, and untrusted `importlib.import_module` / `__import__`. Never pass untrusted bytes to `pickle.loads`, `marshal.loads`, `shelve`, or `yaml.load` (always `yaml.safe_load` or `json.loads` parsed into narrow typed schemas). Never allow untrusted text as a `.format()` template string (`user_tpl.format(obj)` leaks `{0.__class__.__mro__...}` attributes and globals!).
- **Subprocess, path & unpacking safety**: ban `shell=True` on `subprocess.run` / `Popen` with any interpolated input—pass argument vectors `["cmd", arg1, arg2]` with `check=True` and explicit `timeout`. Validate archive/file paths with `Path.resolve().is_relative_to(base_resolved)` and `os.O_NOFOLLOW` where symlinks are untrusted. Bound sequence length *before* destructuring `a, b, c = untrusted_iterable` (Python exhausts arbitrary iterators/huge lists before raising `ValueError`).
- **Exceptions & cryptographic primitives**: never write bare `except:` (catches `SystemExit`/`KeyboardInterrupt`) or silent `except Exception: pass` around authz, validation, or I/O flushes; catch narrow exception classes and chain context with `raise DomainError(...) from err`. Use `secrets` (`secrets.token_bytes`, `secrets.token_urlsafe`, never `random`) for keys/tokens/nonces, and `hmac.compare_digest(a, b)` (never `==`) for constant-time MAC/digest/token verification.
