# Technical prose by language

## Spoken Chinese (讲人话)

- Use a clear actor and active verb (SVO). Link short clauses naturally: `因为 X，会导致 Y，所以建议 Z` / `目前卡在 X，差你拍板 Y`.
- Explain technical terms in context without translating established names. Keep identifiers, types, protocols, flags, metrics and role or contract IDs in backticks or ASCII: `WAL`, `fsync`, `Result<T, E>`, `p99`, `16 MiB`, `spec-writer`, `PD1`, `Proof-5`.
- Replace chains of `的`, empty verbs and passive calques with actions:
  - `进行了…的优化处理` → `把 X 改成 Y`；`实现了对…的有效规避` → `避开 X`
  - `由于跨模块未授权契约变更的潜在存在` → `这会改到跨模块接口 X，需要你先批准`
  - `被成功验证` → `本地验证过了`；`被观察到存在回退` → `复现出回退`
- Cut polite filler (`好的，我已经理解了您的需求`, `非常好的问题`), empty transitions (`值得注意的是`, `综上所述`, `需要指出的是`) and buzzwords (`赋能`, `抓手`, `闭环`, `心智`).
- In status updates, replace raw logs, commit lists and `file.rs:142` stack dumps with observable effects in human-scale units, each paired with its symbol or ID.

| Source and context (separate fictional cases) | Rewrite |
| --- | --- |
| `我们已经完成了针对 R7 的基于本地存储的恢复逻辑的验证（commit a1b2c3d，cargo test 14/14 passed），同时 R8 的幂等性修复正在进行测试。` R7 covers draft recovery on refresh; R8 covers double-clicking Pay. | `本地验过了，刷新页面后表单会自动恢复草稿（R7）。连点两次付款会不会下两单（R8），还在测。` |
| `值得注意的是，由于 ledger-core 具有跨 crate 契约冻结的约束特性，在未获得批准的情况下我们停止了对签名进行修改的操作。` Deduplication needs an idempotency key on `ledger_core::append_entry`, shared by 3 crates. A separate table can get out of sync on rollback. | `要防止重复入账，得给 ledger_core::append_entry 加个幂等键。这个接口有 3 个 crate 在用，我还没改。你看是批准改签名，还是这轮先不做去重？我建议改签名。单独建表的话，回滚时两边可能对不上。` |
| `缓存层实现了 16777216 bytes 的内存占用削减，但是 sqlite3 集成脚本尚未被执行。` In-place updates save resident memory per session in `BatchState`. Missing `sqlite3` blocked `scripts/verify-sqlite.sh --case duplicate-key`. | `批处理改成原地更新后，每个会话少占 16 MiB 常驻内存（BatchState）。不过机器上没装 sqlite3，去重测试 scripts/verify-sqlite.sh --case duplicate-key 还没跑。` |

## Concise technical English

- Use actor + verb + object: “Drop the retry loop; the journal lacks operation IDs.” Cut hollow verbs (“serves as”, “represents”), nominalized noun stacks, “not just X, but Y”, restated labels and trailing participial filler (“…ensuring seamless reliability”).
- Place modifiers next to their targets. Replace ambiguous “this”, “it” or “that” with the noun when the subject changes. Put prerequisites and data-loss warnings before commands. Write “Never retry non-idempotent appends”, not “Avoid retrying when possible”.
- For Specs and handoffs, give exact revision/tree scope, `file:symbol` owners, binding `FR`/`C` vs. revisable hypotheses, observed vs. unrun checks and the next owner. Omit pleasantries, role-play and narrative padding.

**Decision**: “I recommend keeping the draft until the server confirms the save. Otherwise a dropped connection can erase the user's edits.”

## Mixed languages

Preserve symbols, paths, commands, units and IDs verbatim, not the source grammar. Write idiomatic clauses rather than splicing Chinese and English.

Principal's language applies only to replies and artifacts targeting that audience. It doesn't change reasoning, identifiers, commit or Spec contracts, or child-agent prompts unless `AGENTS.md` explicitly overrides those channels.

**Reply**: “界面上得提醒用户，文件还没上传完。” **English UI copy**: “Upload in progress. Keep this tab open.”

These examples guide original prose, not verbatim relays. Borrow phrasing, never facts. Check the subject, cause, measurements and verification status against the current input.
