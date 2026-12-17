# Security Audit Context, Sharp Edges, Triage Brocards, and CI/Crypto Evidence Gates

Cross-language security auditing reference for `defensive-code-assessment` (distilled from Trail of Bits `audit-context-building`, `c-review`, `insecure-defaults`, `sharp-edges`, `fp-check`, `vulnerability-triage-brocards`, `variant-analysis`, `constant-time-analysis`, `zeroize-audit`, and `agentic-actions-auditor`).

## 1. Pre-Verdict Micro-Context & Coverage Discipline

1. **Follow the calls (`audit-context-building`)**: before naming vulnerabilities on unfamiliar subsystems, record per function: *(a)* invariants it establishes (with `file:line`), *(b)* preconditions it takes on faith, and *(c)* what each callee actually guarantees across both success and cold error paths. Never trust a helper's name (`validate_limit`, `sanitize_path`); read the callee and mark any assumption nobody enforces as **`nothing found`**, handing that list directly to vulnerability hunting.
2. **Zero clearing from recalled memory (`c-review`)**: every negative conclusion ("mitigated upstream", "fixed by CVE patch") must cite a live `file:line` in the audited checkout—never clear a pass from parametric memory. Partition broad audits by **location** (function slices with explicit site accounting across cold error paths) plus a bounded class sweep over uncovered bug classes; finding one bug in a function raises the prior and **never** closes the remaining sites or classes.
3. **Variant analysis (`variant-analysis`)**: once one real defect is confirmed, extract its root-cause mechanism (not surface identifier), write an exact pattern matching *only* the known site to prove calibration, then generalize **one syntactic/semantic constraint at a time**, reading all matches after each step and stopping before noise exceeds 50%.

## 2. API Sharp Edges ("Pit of Success") & Insecure Defaults

Audit security-relevant APIs, constructors, and config schemas against three adversaries (**Scoundrel** controlling config/inputs, **Lazy Developer** copy-pasting defaults, **Confused Developer** swapping same-typed arguments):

| Footgun Category | High-Risk Signal | Misuse-Resistant Design / Remediation |
| --- | --- | --- |
| **1. Caller-selected algorithm / mode** | `algorithm`, `cipher`, `mode`, or header-driven `"alg": "none"` / RS256→HS256 key confusion | Pin one vetted construction per API entry (`AEAD`, `Argon2id`); never let untrusted headers select primitives |
| **2. Zero / empty / negative defaults** | `timeout=0`, `otp_lifetime=0`, `max_attempts=-1`, `key=""`, `verify_tls=false`, fallback hardcoded secret | Make the strictest posture the default; reject `0`, negative, empty, or fallback-secret values at construction (`insecure-defaults`: trace candidate default to the live security decision before filing) |
| **3. Primitive bytes vs. semantic types** | `(byte[] key, byte[] nonce, byte[] tag)` swappable without type error; standard `==` on MACs/tags | Wrap distinct concepts (`EncryptionKey`, `Nonce`, `AuthTag`) in dedicated types; enforce constant-time tag equality |
| **4. Unvalidated constructor/config cliffs** | Safe parameter default (`algo = "sha256"`) with zero validation when callers pass `"md5"` or typos (`verify_ssl: fasle`) | Validate constructor and config combinations eagerly at startup; fail closed on unknown keys or dangerous flag pairs (`bypass_auth_for_health_checks` + `health_check_path: "/"`) |
| **5. Silent boolean / catch-all failures** | `verify()` returning `bool` (easily ignored) or returning `true` when key/config is absent; empty `catch` blocks | Return typed errors marked `[[nodiscard]]` / `Result` or throw; missing key/verifier must fail closed |
| **6. Stringly-typed permissions & queries** | Comma-joined role strings (`"read,write" + role`), string-concatenated SQL/shell/URLs | Typed capability sets/enums, parameterized queries, structured URL builders |

## 3. False-Positive Refutation & The Seven Triage Brocards

Before escalating automated or external findings, restate the exact claim, root cause, trigger, impact, and threat model (`fp-check` Step 0—incoherent claims collapse immediately), trace full source-to-sink data flow across callers, and test against the **7 Triage Brocards** (adapted from William Woodruff / Trail of Bits `vulnerability-triage-brocards`):

1. **No Vulnerability Without a Threat Model**: must articulate *"an attacker with [capability] can [action] to achieve [harm]"* under the system's real deployment boundary.
2. **No Exploit from the Heavens**: dismiss if triggering the bug requires attacker capabilities that already equal or subsume the claimed impact.
3. **No Vulnerability Outside of Usage**: verify the vulnerable path is reachable by real callers/configs (check downstream consumers before dismissing library APIs).
4. **No Vulnerability from Standard Behavior**: correct implementation of a mandated spec targets the standard, not the code—*unless* the project explicitly promised a stricter posture and failed to uphold it.
5. **No Vulnerability from Documented Security Contract**: explicitly documented unsafe/low-level behavior with clear misuse warnings shifts the finding to misusing downstream callers.
6. **No Cure Worse Than the Disease**: weigh practical severity against remediation blast radius and ecosystem breakage.
7. **The Report Is Neither Necessary nor Sufficient**: strip CVE IDs and CVSS scores; judge purely on verified code evidence, and check whether individually low-impact primitives compose into a multi-step **exploit chain** before discarding them.

## 4. Constant-Time, Secret-Zeroization & Agentic CI Workflow Gates

- **Constant-time static triage (`constant-time-analysis`)**: treat variable-time instruction hits (hardware `IDIV`/`SDIV`/`REM`, secret-dependent branches, early-exit `memcmp`/`==`, secret-indexed table lookups/encodings, weak RNG) as a **data-flow worklist**, never an automatic verdict. Trace operands to confirm secret dependence (key/plaintext/nonce/tag vs. public length/block count), and verify compiled crypto across multiple architectures and optimization levels (`O0..O3`, `Os`, `Oz`) because constant-divisor strength reduction frequently reverts to hardware division under `Os`/`Oz` or `riscv64`.
- **Compiler-verified secret wiping (`zeroize-audit`)**: require source-level approved wipes on all exit/error paths (`MISSING_SOURCE_ZEROIZE`, `PARTIAL_WIPE`, `NOT_DOMINATING_EXITS`, `SECRET_COPY`), and require **IR/MIR or assembly diff evidence** (`O0` vs `O1`/`O2`) before claiming `OPTIMIZED_AWAY_ZEROIZE`, `STACK_RETENTION`, or `REGISTER_SPILL`.
- **Agentic CI / GitHub Actions workflows (`agentic-actions-auditor`)**: when auditing `.github/workflows/*.yml` (resolving local composite actions and reusable `uses:` one level deep) that invoke AI coding agents (`claude-code-action`, `run-gemini-cli`, `codex-action`, `ai-inference`), check all 9 vectors: **(A) `env:` intermediary injection** (`env:` binds `${{ github.event.* }}` while the `prompt:` YAML looks clean), **(B) direct `${{ github.event.* }}` in prompts**, **(C) runtime `gh issue/pr view` or `gh api` fetches of untrusted text**, **(D) `pull_request_target` + PR-head checkout**, **(E) untrusted CI error-log / `workflow_dispatch` injection**, **(F) `$()` subshell expansion in allowed tools**, **(G) `eval` / `$()` consuming agent step outputs**, plus severity amplifiers **(H) `danger-full-access` / `Bash(*)` / `--yolo`** and **(I) wildcard `allowed_non_write_users: "*"` / `allow-users: "*"`**.
