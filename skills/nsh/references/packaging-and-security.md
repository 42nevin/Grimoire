# Packaging and security

Reviewed 2026-10-20. Sources: [Packaging](https://nsh.dev/docs/packaging.md), [Signed packages](https://nsh.dev/docs/signed-packages.md), [Sandbox and capabilities](https://nsh.dev/docs/sandbox-and-capabilities.md), [Standard modules](https://nsh.dev/modules/standard-modules.md), [CLI](https://nsh.dev/docs/cli.md), [Web](https://nsh.dev/docs/web.md).

## Distinguish the artifacts

| Command | Result | Consumer |
|---|---|---|
| `nsh build` | TSX bundle/source/bytecode, assets and related metadata; Rust roots have no JS bundle | A host that embeds NSH |
| `nsh package --target ...` | Installable application, or static web output | End user or static web server |
| `nsh publish` | Local signed `.nshpkg`, optionally a separate source map | A host that verifies and runs downloaded modules |

Despite its name, `nsh publish` does not deliver an update to users. Package hosting, downloading, rollout and recovery belong to the application. Creating a package and uploading it are distinct operations.

Packaging uses the prebuilt runtime for TSX apps; apps with their own Rust crates build a corresponding runner. Keep runtime, CLI, generated declarations and app crates compatible. Preserve identity, version/build, assets, capability metadata, theme and source maps as required by the host. Investigate the current documentation's `theme` packaging warning against the installed version before adopting its suggested workaround.

iOS device signing needs the intended identity and provisioning profile. Android's default debug key is not release signing. macOS packages are ad hoc signed and need Developer ID signing/notarization for the appropriate distribution route. Confirm the actual target and signing requirements rather than equating a locally runnable artifact with a distributable release.

## Signed module trust

QuickJS does not validate arbitrary bytecode. Load raw bytecode only from an established trusted application resource path or through the documented verified-package path. A downloaded `.nshc` is not safe because it has the right extension. Desktop `Bundle::bytecode`/trusted readers are unsafe APIs whose caller must establish trust.

The documented signing model uses an offline root key, root-certified release keys scoped to app ids and validity windows, and package signatures. Host apps trust root public keys. Keep root/release secrets out of logs and source control. Follow existing key custody rather than creating a new trust hierarchy as incidental setup.

`nsh verify package.nshpkg --root root.pub` checks against an explicit trusted root. Without `--root`, the CLI only checks the package's own signature; that is not proof of trust by the host. Host verification also involves certificate scope/time, revocations, minimum runtime, file hashes and persisted build history. Test refusal without destroying the previously running healthy app.

Raise build numbers for signed releases. Preserve the trust store's accepted-build history and monotonically increasing revocation-list sequence; deleting state to make an older package load defeats rollback protection. The GPUI guide documents verification followed by separate acceptance after a health check (`verify_package`, `run_package`, `accept_package`); do not assume all hosts offer that lifecycle.

`minRuntime` defaults to the building CLI's version. Lowering it is a compatibility claim that requires running the package on that older host. Signed packages carry source as well as bytecode; documented bytecode-version fallback does not make missing APIs available. Unknown capability restrictions must not widen access.

A bundled source map can include original source. Select `--source-map package`, `file`, or `none` deliberately; retain a separate map with its exact package when using `file`. `--strip-debug` removes positions that later symbolication needs. Use `nsh symbolicate matching-map reported-error.txt` for external maps.

## Runtime limits and hardening

Embedded TSX apps have host-controlled memory, stack, load/call time and resource limits; standalone apps follow a different limits policy. Limits on JS calls are per call, not accumulated lifetime. Some time overruns interrupt a call while leaving the VM alive, while memory/quota exhaustion can stop it. Distinguish recoverable errors from a fatal stopped VM before deciding whether to restart.

Release loads outside development are hardened: dynamic code creation is disabled and shared prototypes are restricted. Dev-server bundles remain unhardened even when minified with `--release`. Test the actual packaged load; a successful development session is insufficient.

These VM rules concern code running in QuickJS. Pure Rust roots have no QuickJS VM, and host-registered native code executes with host authority. Do not describe the sandbox as a restriction on arbitrary native code.

## Capabilities and grants

An app declaration and its embedding host's grant intersect. Set grants before loading the next app and check invalid-grant failures; do not continue on the assumption that a rejected restriction was installed.

Omitting `capabilities` permits the general APIs described by the sandbox guide; adding it denies unlisted capabilities. This is not a universal grant to every standard-module operation: raw sockets, files and child processes have their own explicit grant requirements. Use the current standard-module contract for these APIs.

- HTTP/image/video access uses network rules; native HTTP redirects are checked at each hop. Wildcard subdomains do not automatically include the apex domain.
- Raw TCP uses exact `network.sockets` host/port grants, not broad HTTP host rules.
- WebSocket handshakes use the documented HTTP grants; browser transport and redirect behavior differ from native transport.
- WebView grants concern page/navigation access; do not claim they restrict all of a page's subresources. Backend-specific frame handling can differ.
- Clipboard and status-bar operations have dedicated capabilities. Per-app `nsh/storage` has its own scope rather than a general filesystem grant.
- `fs/promises` uses `fs.read`/`fs.write` roots and checks symlink boundaries. Inspect errors for refusal versus ordinary missing-file/I/O failures.
- `process` commands are granted by exact command name, with separately allowed environment names and working-directory constraints. They use argv directly, not an implicit shell. Check exit codes as well as rejected calls.

Registered native components/functions are not constrained by the app's capability declaration. Validate their arguments and enforce the host's intended access at that boundary.

Headless tests bypass declared capabilities. Validate denial, permitted access and host narrowing on the target host or packaged application. For web output, browser CORS, secure-context, redirect and permissions rules remain relevant even when an NSH grant allows an operation.
