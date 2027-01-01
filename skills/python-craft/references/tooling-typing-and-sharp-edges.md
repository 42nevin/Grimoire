# Modern Python Tooling, Typing & Sharp Edges

## 1. Example `pyproject.toml` (`src/` layout) & PEP 723 Templates — adapt to supported versions

```toml
[build-system]
requires = ["uv_build>=0.6,<0.10"]
build-backend = "uv_build"

[project]
name = "example-pkg"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[dependency-groups]
dev = [{ include-group = "lint" }, { include-group = "test" }, { include-group = "audit" }]
lint = ["ruff", "ty"]
test = ["pytest", "pytest-cov"]
audit = ["pip-audit"]

[tool.ruff]
line-length = 100
target-version = "py311"

[tool.ruff.lint]
select = ["ALL"]
ignore = ["D", "COM812", "ISC001"]

[tool.ty.environment]
python-version = "3.11" # MUST live under [tool.ty.environment], not [tool.ty]

[tool.ty.terminal]
error-on-warning = true

[tool.ty.rules]
possibly-unresolved-reference = "error"
unused-ignore-comment = "warn"

[tool.pytest.ini_options]
addopts = ["--strict-markers", "--cov=example_pkg", "--cov-fail-under=80"]
```

Standalone PEP 723 script (`uv run script.py`):
```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx>=0.27"]
# ///
```

## 2. Semantic & Security Sharp-Edge Matrix

Partial mechanical coverage is bundled in the opt-in preset [../assets/ruff-craft.toml](../assets/ruff-craft.toml) (`ruff check --config skills/python-craft/assets/ruff-craft.toml <target>`): covers mutable defaults (`B006`), late-binding loop closures (`B023`), literal `is` / `== None`/`True` (`F632`/`E711`/`E712`), `eval`/`exec`/`pickle`/`shelve`/`yaml.load` (`S102`/`S307`/`S301`/`S506`), `subprocess` `shell=True` (`S602`), bare `except:` / `except: pass` (`E722`/`S110`), `random.*` (`S311`), and builtin shadowing (`A001`–`A003`). **Manual review is still required** for uncovered rows: shared mutable class attributes (`class S: acl = []`), `marshal` (`S302`, not selected here), untrusted `.format()` templates, iterator vs. sequence unpacking arity, `==` MAC/digest comparisons (`hmac.compare_digest`), stdlib-shadowing filenames (`random.py`, etc.), and pure-Python secret big-int math.

| Anti-Pattern | Failure Mode | Fix |
| --- | --- | --- |
| `def f(x, buf=[]):` / `class S: acl = []` | Shared list mutated across calls/instances | `buf: list[T] \| None = None`; `@dataclass` `field(default_factory=list)` |
| `[lambda: x for x in items]` | Late-binds `x` to final iteration value | `[lambda x=x: x for x in items]` or `functools.partial` |
| `code is 200` / `role is "admin"` | Accidental CPython `[-5, 256]`/intern hit; fails on `257`/runtime str | `==` for values; `is`/`is not` only for `None`/bool/sentinels |
| `pickle.loads(b)` / `yaml.load(b)` | RCE via `__reduce__` or YAML object tags | `json.loads` / `yaml.safe_load` + schema validation |
| `user_fmt.format(ctx)` | `{0.__init__.__globals__[os]...}` secret leak | `string.Template`, key allowlist, or sandboxed Jinja2 |
| `subprocess.run(f"cmd {p}", shell=True)` | Shell metacharacter command injection | `subprocess.run(["cmd", str(p)], check=True, timeout=30)` |
| `a, b, c = it` vs `a, *rest = it` | Wrong arity raises `ValueError` for fixed unpacking (CPython detects excess at item four); starred collects the tail | Accept valid iterators; bound collection and expensive producers separately |
| `except:` / `except Exception: pass` | Traps `KeyboardInterrupt`/`SystemExit`; hides failed flushes/auth | Catch narrow errors; `raise ... from exc` |
| `random.*` / `mac == expected` | Recoverable MT19937 state; prefix-timing leak | `secrets` module; `hmac.compare_digest(mac, expected)` |
| Pure-Python secret big-int math | Variable-width `int` bit-length timing leak | Vetted native constant-time crypto (`cryptography`, `PyNaCl`) |
