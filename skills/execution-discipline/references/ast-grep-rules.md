# `ast-grep` Discovery & Multi-Constraint YAML Rule Reference

Use `ast-grep` strictly **read-only during discovery** (`outline`, `run -p`, `scan --rule` / `--inline-rules` without `-U` or `--update-all`). YAML `fix` rules preview syntactic replacements during `scan` without writing files; do not promote discovery previews directly to semantic edits, and apply rewrites only during an explicitly authorized edit. Keep recurring CI/repository AST lint authoring and non-vacuity checks in `verification-craft/references/harness.md` and `verification-craft/references/mechanical-ast-lint-authoring.md`.

## 1. `ast-grep outline` (Declarations, Imports, Exports, Direct Members)

Local syntax-only map with line numbers. Does **not** resolve references, infer types, follow re-export chains, or build a call graph—use `ast-grep run`, `rg`, or compiler-backed tools for those, then outline candidate files.

| Flag | Values / Behavior |
| :--- | :--- |
| `--items <KIND>` | `structure` (local declarations), `exports` (public API), `imports` (dependencies), `all`, or `auto` (default: `structure` for a file, `exports` for a directory). Directory `auto` (`exports`/`names`) omits members even in `--json`; pass `--items all --view expanded` when you need imports, signatures, and members on a directory. |
| `--view <VIEW>` | `names` (dir scans), `signatures` (1 line/item), `digest` (signatures + member names), `expanded` (1 line/member + line number), or `auto` (default). |
| `--match <REGEX>` | Case-sensitive Rust regex filtering top-level items by name or top-level first line/signature (an inline `Row { needle(){} }` matches `needle`, whereas a multiline member body does not). |
| `--type <LIST>` | Comma-separated top-level symbol types (e.g. `struct,enum,function,class`); `--type method` matches top-level Go receiver methods (e.g. `Run`), not nested TypeScript class methods. |
| `--pub-members` | Hides TS `private` members when members are printed, while retaining ECMAScript `#private` fields/methods. |
| `--json[=stream]` | Structured JSON (`--json` array; `--json=stream` JSONL) with `items[].members[]` (`name`, `symbolType`, `signature`, 0-based `range`) for `jq` member filtering. |

```sh
ast-grep outline <file> --items all --json \
  | jq -r '.[].items[] | .name as $c | .members[]?
      | select(.symbolType=="method") | "\($c).\(.name):\(.range.start.line+1)"'
```

## 2. `ast-grep run` & `scan` CLI Basics

- **Pattern search**: `ast-grep run -p '<PAT>' --lang <LANG> [--strictness <MODE>] [--json[=pretty|stream|compact] | --files-with-matches] <path>`
  - `--json` and `--files-with-matches` are mutually exclusive (exit 2); `--json=stream` emits JSONL (one compact object per line).
  - `--strictness`: `cst` (exact CST; tolerates neither extra source comments nor trailing commas), `smart` (default; tolerates extra source comments and trailing commas), `ast` (tolerates trailing commas, not extra source comments), `relaxed` (named AST nodes + text; not symmetric for comments—pattern `f(/*c*/a)` misses `f(a)`), `signature` (named node kinds only), `template` (text only, ignoring node kinds).
  - Common traversal flags: `--globs '!**/test/**'`, `--no-ignore <hidden|dot|exclude|global|parent|vcs>`, `--follow` work across `run`/`scan`/`outline`; `--inspect <nothing|summary|entity>` works on `run`/`scan` (`outline` exits 2). `--custom-languages <allow|ignore|trust|revoke>`: `ignore` skips custom parsers, `allow` loads native parsers (review before enabling), and `trust`/`revoke` mutate remembered project trust (help/setup only, not read-only discovery).
- **Rule scan (read-only)**: `ast-grep scan --rule <rule.yml> <path>` or inline against stdin/path (matches `async function` declarations containing direct or nested `await`, not sync functions or functions without `await`):

```sh
echo "async function f() { await g(); }" \
  | ast-grep scan --inline-rules 'id: test
language: javascript
rule:
  pattern: async function $F($$$) { $$$ }
  has:
    pattern: await $EXPR
    stopBy: end' --stdin --json
```

Use single quotes around `--inline-rules` or escape `\$VAR` in double quotes so the shell does not expand metavariables. `--json` prints a bare JSON array (0-based `range.start.line`; `metaVariables.single.<NAME>.text` and `metaVariables.multi.<NAME>[]`).

## 3. Complete YAML Rule Schema

Required top-level keys: `language`, `rule`. Setting an explicit `id` is strongly recommended (omitted `id` becomes empty for `--inline-rules` and defaults to the filename stem for `--rule`). Optional keys: `utils` (named reusable rules for `matches`), `rewriters` (named sub-rewriters for `transform` `rewrite`), `constraints` (per-single-metavariable post-filters), `transform` (metavariable string/rewrite transforms), `fix` (rewrite template previewed by `scan`), `message`, `severity`, `note`, `labels`, `files`, `ignores`, `url`, `metadata`.

A rule object combines its fields with implicit logical AND; the scan root rule requires at least one positive key (`pattern`, `kind`, etc.—not every sub-rule needs a positive key). Use explicit `all` whenever metavariable binding order matters.

### Atomic Rules
- `pattern`:
  - String form: `pattern: console.log($ARG)`
  - Object form for ambiguous syntax or strictness control:
    ```yaml
    pattern:
      context: 'func _(){ os.Exit($$$) }'
      selector: call_expression
      strictness: relaxed
    ```
- `kind`: Tree-sitter node kind (e.g. `function_declaration`) or ESQuery child selector—note `kind: call_expression > identifier` matches the child `identifier` (e.g. `foo` in `foo(x)`, like `identifier` `inside` `call_expression`), **not** `call_expression` `has` `identifier`. Confirm language-specific names with `--debug-query=sexp --lang <LANG>`.
- `regex`: Rust regex matching anywhere within node text (`oo` matches `foo`; anchor with `^...$` for full-text equality). Non-positive—pair with `kind`/`pattern` at the scan root.
- `nthChild`: 1-based named-child index — integer (`1`), `An+B` string (`2n+1`), or object `{ position, reverse: true, ofRule: <Rule> }`.
- `range`: 0-based character range `{ start: { line, column }, end: { line, column } }` (`start` inclusive, `end` exclusive).

### Relational Rules (`inside`, `has`, `precedes`, `follows`)
- `inside`: target node is inside an ancestor matching the sub-rule. Supports `stopBy` and `field`.
- `has`: target node has a descendant matching the sub-rule. Supports `stopBy` and `field`.
- `precedes` / `follows`: target node appears before/after a sibling matching the sub-rule. Supports `stopBy` (no `field`).
- `stopBy`:
  - `neighbor` (default): stops immediately if the adjacent node does not match.
  - `end`: traverses all the way to root (`inside`) or leaves (`has`)—**crosses nested function/class/block scopes**, so prefer a bounded `<Rule object>` stop whenever scope isolation matters.
  - `<Rule object>`: stops inclusively when an intermediate node matches the stop rule.
- `field`: narrows `inside`/`has` to a named Tree-sitter grammar field (e.g. `field: operator`, `field: body`).

### Composite Rules (`all`, `any`, `not`, `matches`)
- `all: [<Rule>, ...]`: ordered logical AND (guarantees metavariable binding order).
- `any: [<Rule>, ...]`: logical OR across alternatives.
- `not: <Rule>`: logical negation of a single sub-rule.
- `matches: <utility-rule-id>`: invokes a reusable (or recursive) rule defined under top-level `utils:`.

### Metavariables & `constraints`
- `$VAR`: single named AST node (`$META`, `$META_VAR`; invalid: `$lower`, `$123`, `$A-B`). Repeated `$A == $A` checks **structural** equality, not byte-for-byte text (`f(a,b)==f(a, b)` matches; `x==y` does not).
- `$$VAR`: matches unnamed nodes (operators/punctuation) **and also permits named nodes** (e.g. `$$OP` matches both `+` and `a`, whereas `$OP` misses unnamed `+`).
- `$$$ARGS` / `$$$`: zero or more AST nodes (non-greedy; e.g. `f($$$FIRST, b, $$$LAST)` splits at the first `b`).
- `$_` / `$_VAR`: non-capturing wildcard; repeated occurrences match independently.
- **Exclusive node rule**: a metavariable must be the sole text of an AST node (`obj.on$EVENT()` and `"Hello $WORLD"` match literally and miss dynamic tokens; `a $OP b` exits 8 with multiple AST nodes). In JS/TS, bare `"$X"` captures a single `string_fragment` node (not empty `""` or strings split across escape sequences).
- `constraints:`: filters captured **single** metavariables (`$VAR`, not `$$$ARGS`—a constraint on multi-capture `$$$ARGS` does not filter it) by sub-rules (`pattern`, `kind`, `regex`, `not`):
  ```yaml
  constraints:
    ARG:
      not:
        kind: string
  ```

### Rewrite Templates (`fix`, `transform` & `rewriters`)
- `fix` accepts a string template interpolating captured metavariables (`fix: this.logger.info($ARG)`) or a `FixConfig` object with real matcher rules for `expandStart`/`expandEnd`:
  ```yaml
  fix:
    template: 'this.logger.info($ARG)'
    expandStart: { regex: ',' }
    expandEnd: { regex: ',' }
  ```
- `transform:` derives new metavariables for `fix` (`substring`, `replace`, `convert`, or `rewrite` referencing top-level `rewriters:` — never `utils:`, which is only for `matches:`).
- **Discovery discipline**: `ast-grep scan --rule ...` previews `fix` output without mutating files. Syntactic previews do not preserve semantics or operator precedence (e.g. unwrapping `debug(a+b) * c` into `a+b * c`), so never promote discovery previews directly to edits, and never pass `-U` / `--update-all` during discovery.

## 4. Complete Multi-Constraint Examples

```yaml
# Find `await` without a `try_statement` ancestor before the four listed stops
# (syntactic preview only — not full exception or same-function analysis:
# generator declarations/expressions are not stops; catch/finally count as inside)
id: await-outside-try-until-stops
language: javascript
rule:
  pattern: await $EXPR
  not:
    inside:
      kind: try_statement
      stopBy:
        any:
          - kind: function_declaration
          - kind: function_expression
          - kind: arrow_function
          - kind: method_definition
```

```yaml
# Preview `console.log($ARG)` with no `catch_clause` ancestor and ANY ancestor
# `method_definition` having ANY descendant `await` (nested scopes count both ways;
# regex rejects raw `$ARG` starting with `"DEBUG`, not all DEBUG literals; read-only under `scan`)
id: log-under-method-with-await-descendant
language: typescript
rule:
  all:
    - pattern: console.log($ARG)
    - inside:
        kind: method_definition
        has:
          pattern: await $EXPR
          stopBy: end
        stopBy: end
    - not:
        inside:
          kind: catch_clause
          stopBy: end
constraints:
  ARG:
    not:
      regex: '^"DEBUG'
fix: this.logger.info($ARG)
```

```yaml
# Functional sub-rewrite via top-level `rewriters:` + `transform: rewrite`
# (syntactic preview only under `scan` — unwrapping `debug(a+b) * c` changes precedence)
id: rewrite-console-args
language: javascript
rule:
  pattern: log($$$ARGS)
rewriters:
  - id: strip-debug
    rule:
      pattern: debug($X)
    fix: $X
transform:
  CLEAN:
    rewrite:
      rewriters: [strip-debug]
      source: $$$ARGS
fix: emit($CLEAN)
```

## 5. Valid-AST Traps & `--debug-query`

Zero matches from `run -p` can mean either "absent" or "wrong AST node shape":
- **Rust qualified paths**: short (`env::var($X)`) and full (`std::env::var($X)`) paths are distinct AST nodes; test both forms or inspect with `--debug-query=pattern`.
- **Go qualified calls**: bare `os.Exit($$$)` / `fmt.Println($$$)` parse as `type_conversion_expression` (`--debug-query=pattern` shows conversion) and match nothing; wrap with object `pattern: { context: 'func _(){ os.Exit($$$) }', selector: call_expression }`.
- **TypeScript function patterns**: bodyless `async function $F($$$)` matches `function_signature` overloads (not `function_declaration`), while braced `async function $F($$$) { $$$ }` still misses functions with explicit return types or generics—use `kind: function_declaration` + `has` to cover all declarations.
- **Kotlin node kinds**: member access uses `navigation_expression` / `simple_identifier` (not `member_expression` / `identifier`), while `identifier` *does* match package declarations like `package my.foo`. Confirm with `ast-grep run -p '<snippet>' --lang <LANG> --debug-query=cst|ast|pattern|sexp` (`--lang` required). Seeing `(ERROR (UNEXPECTED '$'))` at metavariables in `--debug-query` is normal; always verify against a known positive snippet.
