# Security Audit Context, Sharp Edges, Triage Brocards & CI/Crypto Gates

## 1. Micro-Context, Cold Paths & Variant Analysis

1. **Callee verification**: per function record *(a)* established invariants (`file:line`), *(b)* unverified preconditions, and *(c)* actual callee guarantees across success + cold error paths. Never trust names (`sanitize_path`); mark unenforced assumptions **`nothing found`**.
2. **Zero memory-based clearing**: every negative claim ("fixed upstream", "mitigated in crate") requires a live `file:line` in the checkout. Partition broad audits by function slices + uncovered bug-class sweep; one bug raises the function's prior and never closes remaining sites.
3. **Calibrated variant analysis**: encode the confirmed root-cause mechanism as an exact pattern matching *only* the known bug first, then relax **1 constraint at a time**, reading all hits and stopping before >50% noise.

## 2. API Sharp Edges & Insecure Defaults (Scoundrel / Lazy / Confused Caller)

| Footgun | Signal | Misuse-Resistant Remediation |
| --- | --- | --- |
| **1. Caller-chosen primitive** | `algorithm`/`cipher`/`mode` param or header `"alg": "none"` / RS256→HS256 | Pin one vetted construction per API (`AEAD`, `Argon2id`); ignore untrusted header alg selection |
| **2. Zero/empty/fallback defaults** | `timeout=0`, `max_attempts=-1`, `key=""`, `verify_tls=false`, hardcoded secret | Strictest default; reject `0`/neg/empty/fallback secrets at init (trace to live decision first) |
| **3. Swappable primitive bytes** | `(byte[] key, byte[] nonce, byte[] tag)`; `==` on MACs | Distinct `EncryptionKey`/`Nonce`/`AuthTag` types + constant-time tag verify |
| **4. Unvalidated config cliffs** | Safe default (`"sha256"`) accepting `"md5"` or typo `verify_ssl: fasle` | Eager startup validation; fail closed on unknown keys or dangerous flag pairs |
| **5. Silent `bool` / empty catch** | `verify() -> bool` or returning `true` when key missing; empty `catch` | `[[nodiscard]]` `Result`/exception; missing key/verifier fails closed |
| **6. Stringly permissions/queries** | `"read,write" + role`; concatenated SQL/shell/URLs | Typed capability enums/sets, parameterized queries, URL builders |

## 3. Seven Triage Brocards (False-Positive Filter)

Restate claim, root cause, trigger, impact, and threat model; verify source-to-sink reachability against:
1. **Threat Model**: concrete *"attacker with [cap] does [action] → [harm]"* within deployment bounds.
2. **No Exploit from the Heavens**: dismiss when trigger already requires capabilities >= impact.
3. **Reachable in Usage**: vulnerable path reachable by real callers/configs (check downstream users on libraries).
4. **Not Mandated Spec Behavior**: spec-mandated behavior faults the spec unless project promised stricter guarantees.
5. **Not Documented Low-Level Contract**: explicit `unsafe`/low-level contract shifts bug to misusing callers.
6. **No Cure Worse Than Disease**: weigh severity vs. remediation breakage.
7. **Code Over CVE/CVSS**: ignore authority scores; check whether low-impact bugs compose into an **exploit chain** before dismissal.

## 4. Constant-Time, Zeroization & Agentic CI Gates

- **Constant-time**: treat `IDIV`/`SDIV`/`REM`, software division helpers (`__aeabi_idiv`, `__udivsi3`, `__umoddi3`), branches, `memcmp`/`==`, table lookups, and weak RNG as a secret-data-flow worklist; check compiled crypto across arches (`x86_64`/`arm64`/`riscv64`) and `O0..Oz` via [../scripts/ct_asm_analyzer.py](../scripts/ct_asm_analyzer.py) (`Os`/`Oz` and `riscv64` revert constant-divisor math to variable-time division).
- **Secret wiping**: check all normal/error exits (`MISSING_SOURCE_ZEROIZE`, `PARTIAL_WIPE`, `NOT_DOMINATING_EXITS`, `SECRET_COPY`); verify CFG exit dominance and `-O0` vs `-O2` IR/MIR preservation via [../scripts/zeroize_ir_audit.py](../scripts/zeroize_ir_audit.py) before filing `OPTIMIZED_AWAY_ZEROIZE`, `STACK_RETENTION`, or `REGISTER_SPILL`.
- **Agentic GitHub Actions (`.github/workflows/*.yml` + 1-level composite/reusable `uses:`)**: check all 9 vectors on AI steps (`claude-code-action`, `run-gemini-cli`, `codex-action`, `ai-inference`): **(A)** `env:` binding `${{ github.event.* }}`, **(B)** direct `${{ github.event.* }}` in prompts, **(C)** `gh issue/pr/api` fetches of untrusted text, **(D)** `pull_request_target` + PR-head checkout, **(E)** untrusted CI log / `workflow_dispatch` inputs, **(F)** `$()` in allowed tools, **(G)** `eval`/`$()` on agent outputs, plus amplifiers **(H)** `danger-full-access`/`Bash(*)`/`--yolo` and **(I)** wildcard `allow-users: "*"` / `allowed_non_write_users: "*"`.
