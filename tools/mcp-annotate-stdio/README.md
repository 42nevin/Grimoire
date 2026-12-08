# Annotate a local stdio MCP server

Use this wrapper when an external server's read-only tools lack an explicit non-destructive hint. Magpie still starts the same child with the same arguments and environment; there is no HTTP listener, background service, or tool execution policy change. The wrapper edits only matching JSON-RPC `tools/list` responses, including pages and batches. It never changes a `tools/call` or weakens an explicit `destructiveHint: true`.

```sh
cd tools/mcp-annotate-stdio
npm ci && npm test
node dist/index.js [--readonly-tools name1,name2] [--no-auto-readonly] -- command [args...]
```

By default an existing `readOnlyHint: true` gains `destructiveHint: false` if omitted. Exact names passed to `--readonly-tools` also get those two hints unless explicitly destructive. Unannotated, unlisted tools stay untouched. These are client-facing **hints**, not permission checks: audit the actual child implementation before listing a name and recheck after upgrades.

## Magpie Library: two external stdio entries

Keep each entry's server name and environment. Replace only its **Command** and **Args**. The examples use `--no-auto-readonly` so only the audited names are normalized. Use native **child** names here (`search`, not `meta_skill__search`). Arguments after `--` are individual argv elements, not a shell command. Preserve the installed child's existing command/arguments if they differ, including any pinned version.

From the package directory, run this to **print** ready-to-copy command/args for both entries. It does not start either server or edit Magpie or Gemini settings:

```sh
node --input-type=module - "$(command -v ms)" "$(command -v uvx)" <<'JS'
import { realpathSync } from 'node:fs';
const [ms, uvx] = process.argv.slice(2);
if (!ms || !uvx) throw Error('Locate the existing ms and uvx executables first.');
const wrapper = realpathSync('dist/index.js');
const entry = (tools, child) => ({
  command: process.execPath,
  args: [wrapper, '--no-auto-readonly', '--readonly-tools', tools, '--', ...child],
});
console.log(JSON.stringify({
  meta_skill: entry('search,load,evidence,list,show,doctor,lint,suggest,validate,config,safety,security,dedup', [ms, 'mcp', 'serve']),
  utm: entry('list_vms,get_vm,get_vm_ip,get_serial_port,wait_for_vm,list_vm_drives,list_vm_shares',
    [uvx, '--from', 'git+https://github.com/neverprepared/mcp-utm', 'mcp-utm']),
}, null, 2));
JS
```

- **meta_skill:** 13 audited read-only tools. Leave `feedback` and `index` on the normal confirmation path.
- **utm:** 7 audited inspection/wait tools. All 15 VM mutation and lifecycle tools retain their upstream hints and normal confirmation behavior.
- **magpie-memory / magpie-artifacts:** intentionally leave these built-in, Magpie-managed servers alone. Wrapping external Library entries avoids depending on edits that a Magpie upgrade could revert.

After applying entries yourself, refresh the Hub tool list. No extra Gemini UI connector or edit to Gemini's MCP config is needed.
