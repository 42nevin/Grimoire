# Chinese & Bilingual Realization (`lang-zh-and-mixed`)

Chinese grammar organizes information through **topic–comment chains** and **short, right-flowing clauses** rather than long nested subordination. That structural law applies across every style—whether writing classic explanatory architecture prose, formal normative specifications, or concise chat updates (`讲人话`).

## 1. Short Right-Flowing Clauses & Topic–Comment Cadence

- **One event or logical step per short clause**: advance complex causality via crisp sequential clauses (`给定场景/对象 → 触发动作 → 机制变化 → 可观测结果`), never 60-character single-breath European subordination chains.
- **Unpack left-branching `的`-stacks (`…的…的…`)**: stacking multiple `的` modifiers before a head noun (*“在主节点租约过期后仍未完成刷盘的处于重试队列中的只读副本请求”*) forces readers to hold modifiers backward in memory before learning what object exists. Cap pre-nominal modifiers at `1–2` tight attributes; promote conditions and relative clauses into forward-flowing clauses (*“主节点租约过期后，若只读副本请求仍在重试队列中且未刷盘，就会……”*).

## 2. Eliminating Translationese & Bureaucratic Nominalizations

- **Use direct active verbs instead of dummy-verb wrappers**: strip `进行 / 予以 / 加以 / 作出 / 实现 + verb-noun` padding:
  - *`对请求进行幂等性校验`* → *`校验请求幂等性`*
  - *`对过期连接进行关闭处理`* → *`关闭过期连接`*
  - *`实现了尾延迟的显著降低`* → *`将 p99 尾延迟从 18.4 ms 降至 5.7 ms`*
- **Prefer unmarked topic-patient or explicit-actor clauses over `被` calques**: English passives translate cleanly into Chinese topic-comment or active subjectless clauses when the actor is obvious (*`配置已加载`*, *`超时分片会自动丢弃`*). Reserve `被` / `遭` for genuine adverse impact or critical blocking boundaries (*`脑裂写入被单调时钟围栏拦截`*), and use `由 [actor] [verb]` when attributing explicit ownership (*`快照由后台线程生成`*).
- **Cut calqued grammatical scaffolding**:
  - Remove inanimate plural `-们` (*`节点们`* → *`各节点`* / *`所有节点`*).
  - Trim `当…的时候` / `在…的过程中` bloat (*`重连时`*, not *`当客户端进行重新连接的时候`*).
  - Strip empty metaconcept frames (*`从并发架构层面上来看`*, *`在吞吐量维度上`*), open-ended *`等 / 等等`* in normative lists, and stacked negatives (*`并非不能避免`* → *`可避免`*; *`无不`* → *`全部`*).
- **Stage verb first, refer back cleanly**: introduce a state transition with a concrete verb clause first, then anchor the next clause with a compact demonstrative noun phrase (*`该租约撤销机制…`*, never an unanchored bare *`这`* spanning multiple clauses).

## 3. Chinese Technical Punctuation

- Use full-width CJK punctuation (`，。；：？！（）`) in Chinese prose; keep ASCII punctuation strictly inside inline code backticks, numeric literals (`18.4 ms`, `99.9%`), and formal English citations.
- Distinguish `、` (coordinate words or short phrases inside one constituent: *`吞吐量、尾延迟与内存峰值`*) from `，` (clause boundaries). Never string four or five independent thoughts together with commas (*一逗到底*)—close complete propositions with `。` or contrast parallel clauses with `；`.
- Place Chinese sentence punctuation outside inline code spans (``先执行 `journal reset --all`。``) so operators never copy trailing full-width marks into a shell.

## 4. Bilingual (`zh` + `en` / Code) Mixing Discipline

Chinese output requirements govern **overall discourse flow and matrix clause structure**—not forcing every individual English noun into Chinese:

- **Apply a term-translation confidence threshold**: translate a foreign (typically English) technical term only when the Chinese equivalent is high-confidence, unambiguous, and idiomatic in software-engineering speech (*`延迟`*, *`吞吐量`*, *`死锁`*, *`幂等性`*, *`快照`*). Whenever translation confidence is low—or dictionary translations yield stiff mechanical/hardware false friends—**keep the original English term**:
  - Keep `fan-out` / `fan-in` for task, RPC, or event dispatch (never EE hardware *`扇出 / 扇入`*).
  - Keep `fixture` / `test harness` / `flaky test` (never mechanical *`夹具`*, *`线束 / 马具`*, or *`雪花 / 脆弱测试`*).
  - Keep `span`, `hook`, `pass`, `mock`, `stub`, `lease` (when *`租约`* fits distributed locks, use it; when forced, keep English), or any term engineers naturally keep in English in `讲人话`.
- **Preserve canonical code & protocol tokens verbatim**: keep code identifiers (`UploadTransport::put_chunk`, `ChunkBuffer`), CLI commands/flags (`--verify-order`), protocol/OS primitives (`WAL`, `fsync`, `CLOCK_REALTIME`, `io_uring`), and standard metrics (`p99`, `MiB`, `ms`) in exact ASCII/code form.
- **Gloss once, lock one term**: once you choose either an idiomatic high-confidence Chinese term (optionally glossed once on first mention: *`围栏令牌（fencing token）`*) or the original English term, keep that single form throughout—never alternate mid-document.
- **Keep matrix clause grammar purely Chinese**: retaining English technical nouns is encouraged; importing English clause grammar is not. Never let embedded English terms infect the surrounding sentence with English post-nominal prepositions, plural `-s`, or mid-clause functional code-switching (*“该 worker hit 了 deadlock because 锁顺序反了”* → *“该 worker 因锁顺序反转而死锁”*; *“用新 fixture 跑完 fan-out 用例”*, not *“测试夹具进行了请求的扇出”*).
