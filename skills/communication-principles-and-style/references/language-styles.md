# Technical prose by language

## Spoken Chinese (讲人话)

- Prefer short SVO clauses: `因为 X，会导致 Y，所以建议 Z` / `目前卡在 X，差你拍板 Y`. Drop `本节将讨论…`, `如前文所述…`; use `在存储里` for `在存储层面上`, `要保证幂等` for `从幂等性的角度来看`. Split `…的…的…` chains. State prerequisites first: `备份校验通过后，再运行 X`. Avoid `并非没有`, `不得不` and open-ended `等` in decisions or stop conditions.
- 一词一义：don't rotate `会话 / 连接 / 通道` for the same concept. Explain established terms in context rather than translating names. Keep technical tokens in backticks or ASCII: `WAL`, `fsync`, `Result<T, E>`, `p99`, `16 MiB`, `spec-writer`, `PD1`, `Proof-5`.
- Replace abstract noun chains and light verbs:
  - `重试并发度的提升导致了尾延迟稳定性的下降` → `同时重试的 worker 一多，p99 延迟就会抖`
  - `对 X 进行修改 / 进行了…的优化处理` → `修改 X / 把 X 改成 Y`；`通过 X 的方式` → `用 X`
  - `实现 X 功能` → state concrete behavior；`存在 X 问题` → state observable symptom；`实现了对…的有效规避` → `避开 X`
  - `由于跨模块未授权契约变更的潜在存在` → `这会改到跨模块接口 X，需要你先批准`
  - `被成功验证` → `本地验证过了`；`被观察到存在回退` → `复现出回退`
- Replace `应该是 X / 基本完成 / 大体正常` or `非常明显 / 毫无疑问` with `还没跑 X，需运行 Y 确认` or `已完成 A，B 还没做`. 报错不写成`已改完待验证`。Keep real uncertainty: `断网重连时可能重复上传`.
- Cut polite filler (`好的，我已经理解了您的需求`, `非常好的问题`), empty transitions (`值得注意的是`, `综上所述`, `需要指出的是`) and buzzwords (`赋能`, `抓手`, `闭环`, `心智`).

| Source and context (separate fictional cases) | Rewrite |
| --- | --- |
| `我们已经完成了针对 R7 的基于本地存储的恢复逻辑的验证（commit a1b2c3d，cargo test 14/14 passed），同时 R8 的幂等性修复正在进行测试。` R7 covers draft recovery on refresh; R8 covers double-clicking Pay. | `本地验过了，刷新页面后表单会自动恢复草稿（R7）。连点两次付款会不会下两单（R8），还在测。` |
| `值得注意的是，由于 ledger-core 具有跨 crate 契约冻结的约束特性，在未获得批准的情况下我们停止了对签名进行修改的操作。` Deduplication needs an idempotency key on `ledger_core::append_entry`, shared by 3 crates. A separate table can get out of sync on rollback. | `要防止重复入账，得给 ledger_core::append_entry 加个幂等键。这个接口有 3 个 crate 在用，我还没改。我建议直接改签名（选项 A，三个调用方一次对齐）；如果单独建本地表（选项 B），回滚时两边可能对不上。你看按改签名推进，还是这轮先不做去重？` |
| `缓存层实现了 16777216 bytes 的内存占用削减，但是 sqlite3 集成脚本尚未被执行。` In-place updates save resident memory per session in `BatchState`. Missing `sqlite3` blocked `scripts/verify-sqlite.sh --case duplicate-key`. | `批处理改成原地更新后，每个会话少占 16 MiB 常驻内存（BatchState）。不过机器上没装 sqlite3，去重测试 scripts/verify-sqlite.sh --case duplicate-key 还没跑。` |

## Concise technical English

- **Words**: “use” for “leverage/utilize”, “can” for “is capable of”, “if” for “in the event that”, “when we prevented X, Y dropped” for “prevention of X diminished Y”. Watch for empty wrappers (*level, perspective, framework, construct, context, in terms of*), hollow verbs (*serves as, represents*), “not just X, but Y”, hedges (*somewhat, fairly, virtually*) and boosters (*very, clearly, obviously*).
- **Flow**: “The client sends a request. The request is handled by the only worker that still owns the lease.” Use “This race condition”, not a clause-referring “This”. Use *although/however* for violated expectations, *whereas* for contrast; avoid “the reason is because” and mechanical *Moreover* chains.
- **Parsing**: retain *that/who/the* to prevent garden paths (“verified that the batch…”). Keep correlatives parallel (`both [to A] and [to B]`, `not only [VP] but [VP]`), verbs aligned with subjects across intervening nouns, and introductory participles attached to the main subject.
- **Usage**: distinguish restrictive `that` from nonrestrictive `, which`. Use serial commas, semicolons between complex items, and pre-noun compound hyphens (*read-only snapshot*, except after *-ly* adverbs). Past tense for runs, present for enduring facts; `if X had happened, Y would have…`, not `if X would have…`. Split infinitives, final prepositions, initial *And/But/Because* and singular *they* are fine when clearer.
- **Literals and instructions**: `Run "journal reset".`, not `Run "journal reset."` “Never retry non-idempotent appends” is not equivalent to “Avoid retrying when possible.”

**Decision**: “I recommend keeping the draft until the server confirms the save. Otherwise a dropped connection can erase the user's edits.”

## Mixed languages

Preserve symbols, paths, commands, units and IDs verbatim, not the source grammar. Write idiomatic clauses rather than splicing Chinese and English.

**Reply**: “界面上得提醒用户，文件还没上传完。” **English UI copy**: “Upload in progress. Keep this tab open.”
