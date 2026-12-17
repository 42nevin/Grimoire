# Modern Python Tooling, Typing, and Sharp Edges Reference

Synthesized from Trail of Bits (`modern-python`, `sharp-edges/references/lang-python.md`, `constant-time-analysis/references/python.md`) and `astral-sh/uv` workspace conventions.

## 1. `pyproject.toml` & PEP 723 Canonical Templates

### Distributable Package (`src/` layout)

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
python-version = "3.11"

[tool.ty.terminal]
error-on-warning = true

[tool.ty.rules]
possibly-unresolved-reference = "error"
unused-ignore-comment = "warn"

[tool.pytest.ini_options]
addopts = ["--strict-markers", "--cov=example_pkg", "--cov-fail-under=80"]
```

- **Configuration gotcha**: set Python version under `[tool.ty.environment] python-version = "3.11"` (putting `python-version` directly under `[tool.ty]` is rejected/ignored).
- **Standalone PEP 723 script** (`uv run script.py` resolves an isolated environment automatically without polluting the repo):
  ```python
  #!/usr/bin/env -S uv run --script
  # /// script
  # requires-python = ">=3.11"
  # dependencies = ["httpx>=0.27"]
  # ///
  ```

## 2. Python Language & Security Sharp-Edge Matrix

| Anti-Pattern | Failure Mechanism | Safe Replacement |
| --- | --- | --- |
| `def add(x, buf=[]):` / `class S: acl = []` | Default/class list mutated across unrelated calls or instances (cross-request auth/data bleed!) | `buf: list[T] \| None = None` (`if buf is None: buf = []`); `@dataclass` `field(default_factory=list)` |
| `[lambda: x for x in items]` | All lambdas close over the final loop value of `x` | `[lambda x=x: x for x in items]` or `functools.partial(fn, x)` |
| `if code is 200:` / `if role is "admin":` | Works by accident on CPython `[-5, 256]` / interned literals; fails at `257` or runtime strings | `==` for values; `is` / `is not` strictly for `None`, booleans, and explicit sentinels |
| `pickle.loads(raw)` / `yaml.load(raw)` | Arbitrary code execution via `__reduce__` or PyYAML object tags | `json.loads` / `yaml.safe_load` + typed schema validation |
| `user_fmt.format(ctx)` | `{0.__init__.__globals__[os]...}` traverses object graph and reads secrets | `string.Template` or pre-validated key whitelist / autoescaped Jinja2 sandbox |
| `subprocess.run(f"tar -xf {p}", shell=True)` | Shell metacharacter command injection (`;`, `$()`, backticks) | `subprocess.run(["tar", "-xf", str(p)], check=True, timeout=30)` |
| `a, b, c = user_seq` | Unbounded iterator/list consumption DoS before `ValueError` | Check `isinstance(user_seq, Sequence) and len(user_seq) == 3` first |
| `except:` / `except Exception: pass` | Swallows `KeyboardInterrupt`/`SystemExit` or masks failed security checks | Catch specific error types; log/propagate with `raise ... from exc` |
| `random.choice` / `mac == expected_mac` | Mersenne Twister state is recoverable from 624 outputs; `==` leaks prefix match length | `secrets.token_bytes` / `secrets.SystemRandom`; `hmac.compare_digest(mac, expected_mac)` |
| Pure-Python secret arithmetic / table lookups | CPython big-int width varies with magnitude (`int` bit-length timing) | Delegate secret-bearing crypto primitives to vetted constant-time native libraries (`cryptography`, `PyNaCl`) |
