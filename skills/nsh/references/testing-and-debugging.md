# Testing and debugging

Sources: [Testing and trace](https://nsh.dev/docs/testing-and-trace.md), [CLI](https://nsh.dev/docs/cli.md), [Rust testing](https://nsh.dev/docs/rust.md#testing), [Dev server and debugging](https://nsh.dev/docs/dev-server-and-debugging.md), [Performance](https://nsh.dev/docs/performance.md), [Architecture](https://nsh.dev/docs/architecture.md), [Sandbox](https://nsh.dev/docs/sandbox-and-capabilities.md).

## Choose evidence for the failure mode

| Question | Useful check | What it does not prove |
|---|---|---|
| Are TSX types/imports valid? | `nsh check App.tsx` | Native runtime behavior or successful loading |
| Do interactions update app state? | `nsh test App.test.tsx` with assertions | Native rendering, accessibility or the embedding host's grants |
| Does the same interaction work with platform input? | `nsh test App.test.tsx --target macos` (or the intended target, if supported) | The embedding host, assistive technology or a packaged release |
| Does a Rust root or boundary behave correctly? | The selected Cargo package/target's headless tests | That the actual host links, loads and tears down correctly |
| What changed in the renderer? | Focused `nsh test ... --trace` | Real screen presentation timing or exact native text metrics |
| Does a host component work? | Interact with it in its registered native host | That a stock development host provides that component |
| Are grants/hardening and updates correct? | Target-host and packaged-load scenarios | Production behavior from a dev-server success alone |

Use the repository harness when present. Enumerate behavioral failure modes before adding necessary tests; prefer externally visible outcomes over source-shape checks. Select the app/test file or Cargo package and target before applying a name filter. Avoid unrelated dependency upgrades as a testing shortcut.

## Headless TSX tests

Tests live in `*.test.ts` or `*.test.tsx`, import `test`, `open`, `expect` from `nsh/test`, and use `open(entry, options)` relative to the test file. A minimal pattern for an app with an `add` test identifier is:

```tsx
import { expect, open, test } from "nsh/test";

test("increments the displayed count", async () => {
  const app = await open("./App.tsx");
  await app.press("id:add");
  expect(app.texts()).toContain("Count: 1");
});
```

Adapt selectors and assertions to real behavior; this illustrative test is not a portable test for every application. Documented commands:

```sh
nsh check App.tsx
nsh test App.test.tsx --filter "increments"
nsh test App.test.tsx --trace
```

Each opened app is fresh and closed at test end. Current `open` options can seed `storage`, stub `network`, specify viewport/safe area, set platform identity and environment, provide host handlers, and control time with a manual clock. Check the pinned test API before using them. Unlisted requests fail by default; `network: "live"` opts into the network. Passing an app entry directly to `nsh test` is a different mode: it opens on the real network and executes steps from standard input. Prefer test files with explicit stubs for repeatable validation.

Selectors include `id:`, `label:`, `text:` and `view:`; bare strings try test id, accessibility label, then text. Use stable `testID`s for localized UI. Steps include `press`, `type`, `submit`, `scroll`, `waitFor` and `wait`; queries include `texts`, `value`, `shows` and `storage`. `type` appends through input events, so set up existing field state intentionally. Use `waitFor` for a delayed observable result rather than guessing a sleep duration.

Test more than the happy path where applicable: refused input, request failure, cancellation, retry, list recycling, changed selection, navigation away, reopening and persistence. For a Rust root, `open(".")` starts the configured root. Apps with Rust crates run through a headless runner built with those crates.

In the checked 0.3.0 CLI, `nsh test` given an app directory without `--target` also runs `cargo test` for its configured Rust crates; `--target` runs the platform tests but skips those Rust tests. `nsh check` runs `cargo check --all-targets` for configured crates before TypeScript checking. `--junit` writes a CI report. A test file or filter narrows the scope; inspect the installed command's help and choose the intended package and target first.

## Rust tests

The current testing guide documents `nsh_testing::Headless::start` with `EngineConfig::new` for a Rust root, and `nsh_testing::tsx` for TSX built against the same registered UI sets as the host. Check exact types, feature flags and imports in the pinned source and examples; documentation snippets may omit context. Use existing Cargo dependency versions and existing test targets.

Exercise observable text, input, event delivery and teardown. A successful source compile or synchronous return does not establish that a later engine error reaches the host. For error integrations, separately observe load refusal, runtime failure, promise rejection and fatal stop as applicable.

## Known limits of headless evidence

- The current `open` defaults to `platform: "ios"` and can simulate other platform identities. This selects platform behavior; it is not a native backend.
- Text measurement is approximate, not CoreText/DirectWrite/Pango/device layout.
- Current docs and the checked 0.3.0 source enforce declared app capabilities in tests. Verify other pinned versions, and validate host-grant narrowing on the actual host.
- Tests exercise the engine and simulated view model, not native focus, assistive technology, window lifetime or media surfaces.
- In the checked 0.3.0 runtime, headless `nsh test` hardens JavaScript; dev-server loads, including `nsh run --release`, do not. Verify other versions and loading paths when security is in scope.

The current CLI also supports `nsh test --target` for macOS, Windows, Linux, GPUI, iOS simulator, Android and browser hosts. These runs use platform input, but still use the development host and its test model; they do not by themselves validate an embedding application's native integration or packaged trust configuration. Inspect `nsh test --help` for the installed version.

## Diagnose before changing code

Identify the failing stage: configuration/import resolution, Rust exports, TSX compile/type-check, host build/link, bundle/asset loading, engine execution, native mounting, or package trust/grants. Record CLI/runtime versions, target backend, exact entry, minimal steps and the error. Confirm UI work is on the intended backend; a Catalyst success is not an AppKit result.

In the checked 0.3.0 CLI, `nsh run` and `nsh dev` start a host; `nsh dev --server-only` serves hosts started separately. Hot updates may preserve module-level state while edits recreate component state. Reproduce from a cold load before attributing a bug to persistence or initialization. Correlate CLI logs, native host logs, application callbacks and the error overlay rather than treating them as interchangeable.

Use `--trace` to inspect mount batches and commit costs around the failed interaction. Prefer operation/view counts for deterministic comparisons; time on the same machine with release builds and repeated samples. Headless timings are not measured screen frame rate. Current `--fps` logging supports macOS, Linux, Windows and iOS; the on-screen overlay is macOS-specific. A low idle FPS alone does not mean slowness.

Retain the exact build's source map for stack traces. Signed packages can carry a map or emit a separate map; `nsh symbolicate` needs the matching artifact. Report what was actually exercised and leave platform-specific claims unverified until target evidence exists.
