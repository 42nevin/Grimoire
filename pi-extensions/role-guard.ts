import os from "node:os";
import path from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { assignedRole, scanWorkspaceCode } from "./pm-no-file-guard.ts";

export type GuardedRole = "verifier" | "scout" | null;

export function detectGuardedRole(
  ctx: ExtensionContext,
  systemPrompt?: string,
  userPrompt?: string,
): GuardedRole {
  const role = assignedRole(ctx, systemPrompt, userPrompt);
  return role === "pm" ? null : role;
}

function normalizePosix(p: string): string {
  return p.split(path.sep).join("/");
}

function isInsideDir(targetAbs: string, baseAbs: string): boolean {
  const rel = path.relative(baseAbs, targetAbs);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function isAllowedScratchOrRecordsPath(rawPath: string, cwd: string): { allowed: boolean; resolved: string } {
  const trimmed = rawPath.trim();
  const expanded =
    trimmed === "~" || trimmed.startsWith("~/")
      ? path.join(os.homedir(), trimmed.slice(1))
      : trimmed;
  const resolved = path.resolve(cwd || process.cwd(), expanded);
  const norm = normalizePosix(resolved);

  if (isInsideDir(resolved, path.resolve(os.tmpdir()))) {
    return { allowed: true, resolved };
  }

  // Allow designated records/ directories outside tracked source trees.
  const hasRecordsSegment = /(?:^|\/)records(?:\/|$)/.test(norm);
  const looksLikeRepoSource = /\/(crates|src|tests|scripts|docs|packages|apps|mcps|tools|skills|specialists)\//.test(
    norm,
  );
  if (hasRecordsSegment && !looksLikeRepoSource) {
    return { allowed: true, resolved };
  }

  return { allowed: false, resolved };
}

export function checkFileWriteForRole(
  role: Exclude<GuardedRole, null>,
  toolName: "write" | "edit",
  rawPath: string,
  cwd: string,
): string | null {
  if (!rawPath || typeof rawPath !== "string") {
    return `[role-guard:${role}] Missing target path for ${toolName}.`;
  }
  const { allowed, resolved } = isAllowedScratchOrRecordsPath(rawPath, cwd);

  if (role === "scout") {
    if (toolName === "edit") {
      return `[role-guard:scout] Scout is strictly read-only on repo files and existing records/ archives (edit blocked on "${resolved}"). Write only new dated reports under records/ or workspace notes.`;
    }
    if (!allowed) {
      return `[role-guard:scout] Scout cannot write inside git checkout ("${resolved}"). Write only new dated reports under records/ or workspace notes; route repo edits to implementor.`;
    }
    return null;
  }

  // Verifier / Test Runner: allow write/edit only in records/ or $TMPDIR scratch (never repo source/tests/scripts/docs).
  if (!allowed) {
    return `[role-guard:verifier] Test Runner / Verifier is strictly read-only on repo source/tests/scripts/docs ("${resolved}"). Write logs/receipts only under designated records/ or $TMPDIR; route code/test edits to implementor.`;
  }
  return null;
}

// Strip single-quoted heredoc bodies (`<<'EOF' ... EOF`) so documentation strings inside bash calls
// do not cause false positives on top-level command inspection.
function stripHeredocBodies(cmd: string): string {
  const lines = cmd.split("\n");
  const kept: string[] = [];
  let endMarker: string | null = null;
  for (const line of lines) {
    if (endMarker !== null) {
      if (line.trim() === endMarker) {
        endMarker = null;
      }
      continue;
    }
    kept.push(line);
    const m = line.match(/<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?/);
    if (m) {
      endMarker = m[1];
    }
  }
  return kept.join("\n");
}

const VERIFIER_POLL_LOOP_RE = /(?:^|[;&|\n])\s*(?:while|until|for)\b[\s\S]{0,400}?\bsleep\s+\d+/m;
const VERIFIER_LONG_SLEEP_RE = /(?:^|[;&|\n])\s*sleep\s+(?:(?:[2-9]\d|\d{3,})s?|[1-9]\d*[mhd])\b/m;

const SCOUT_GATE_PATTERNS: Array<{ re: RegExp; label: string }> = [
  { re: /(?:^|[;&|\n])\s*cargo\s+(?:test|clippy|check|build|nextest|bench|run)\b/m, label: "cargo gate/build" },
  { re: /(?:^|[;&|\n])\s*(?:pytest|uv\s+run\s+pytest)\b/m, label: "pytest" },
  { re: /(?:^|[;&|\n])\s*python3?\s+-m\s+(?:pytest|unittest)\b/m, label: "python tests" },
  { re: /(?:^|[;&|\n])\s*(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|build|lint|typecheck|check)\b/m, label: "JS/TS test/build gate" },
  { re: /(?:^|[;&|\n])\s*(?:make|ninja|cmake\s+--build|go\s+(?:test|build)|swift\s+(?:test|build)|node\s+--test|(?:npx\s+)?(?:jest|vitest))\b/m, label: "build/test gate" },
  {
    re: /(?:^|[;&|\n])\s*(?:bash\s+|sh\s+|python3?\s+)?(?:\S*\/)?scripts\/(?:test|verify|check|qualify|build|lint|run[_-][\w-]*tests?|record[_-]run)(?:[_-][\w-]+)?\.(?:sh|py)\b/m,
    label: "verification gate script",
  },
];
const GIT_WRITES = new Set([
  "commit", "checkout", "switch", "reset", "restore", "rebase", "merge", "cherry-pick", "push",
  "pull", "fetch", "apply", "revert", "add", "rm", "mv", "clean",
]);

// Recognize common direct commands, not a shell sandbox. Match the whole
// subcommand: merge-base reads history; two-argument merge-tree writes objects.
function mutatesGit(shell: string) {
  const git = /(?:^|[;&|\n])\s*git\s+(?:-C\s+(?:"[^"]*"|'[^']*'|\S+)\s+)?([\w-]+)(?=\s|$|[;&|])([^\n;&|]*)/gm;
  for (const [, op, tail] of shell.matchAll(git)) {
    if (GIT_WRITES.has(op)) return true;
    const args = tail.trim().split(/\s+/);
    const first = args[0];
    if (op === "stash" && !["list", "show"].includes(first)) return true;
    if (op === "worktree" && /^(add|remove|move|prune|lock|unlock|repair)$/.test(first)) return true;
    if (op === "branch" && /^(?:-[dDmM]|--delete|--move)$/.test(first)) return true;
    if (op === "merge-tree" && !["--trivial-merge", "--help", "-h"].includes(first)
        && (first.startsWith("-") || args.length === 2)) return true;
  }
  return false;
}

const AST_REWRITE = /(?:^|[;&|\n])\s*(?:ast-grep|sg)\b[^\n;&|]*(?:--update-all|--interactive|(?:\s|^)-(?:[A-Za-z]*[Ui]))(?=\s|$|[;&|])/m;

type ActiveRole = Exclude<GuardedRole, null>;
const RUN_IN_BASH = "Run build/test gates via bash so headless-run wraps long suites; do not poll with sleep.";

function writeViolation(role: ActiveRole, target: string, cwd: string) {
  const targetPath = target.trim().replace(/^(['"])(.*)\1$/, "$2")
    .replace(/^\$(?:TMPDIR|\{TMPDIR\})(?=\/)/, os.tmpdir());
  if (targetPath === "/dev/null") return null;
  if (/[$\x60]/.test(targetPath)) return "[role-guard] Use literal records/ or scratch write targets.";
  return checkFileWriteForRole(role, "write", targetPath, cwd);
}

function shellWrites(role: ActiveRole, code: string, cwd: string) {
  for (const m of code.matchAll(/"[^"]*"|'[^']*'|>>?(?![>&])\s*("[^"]*"|'[^']*'|[^\s;&|]+)/g)) {
    if (!m[1]) continue;
    const violation = writeViolation(role, m[1], cwd);
    if (violation) return violation;
  }
  for (const m of code.matchAll(/(?:^|[;&|\n])\s*(tee|touch|rm|mv|cp|mkdir|truncate|unlink|sed|perl)\s+([^;&|\n]+)/g)) {
    const [, cmd, args] = m;
    const inPlace = cmd === "sed" || cmd === "perl";
    if (inPlace && !/(?:^|\s)-(?:[a-zA-Z]*i|-in-place)/.test(args)) continue;
    const paths = (args.match(/"[^"]*"|'[^']*'|[^\s]+/g) ?? []).filter((x) => !x.startsWith("-"));
    for (const target of cmd === "cp" || inPlace ? paths.slice(-1) : paths) {
      const violation = writeViolation(role, target, cwd);
      if (violation) return violation;
    }
  }
}

function scriptWrites(role: ActiveRole, code: string, cwd: string) {
  const writes = /\b(open(?:Sync)?|(?:writeFile|appendFile|unlink|rm|mkdir|truncate)(?:Sync)?|createWriteStream|writeTextFile|(?:\b(?:os|fs|Deno|posix|nt)\.|(?<!\.))remove|rmdir|File\.write)\s*\(\s*([^,\n)]+)(?:,\s*([^,\n)]+))?/g;
  for (const [, method, arg, mode] of code.matchAll(writes)) {
    if (method.startsWith("open") && (!mode || !/['"][rwaxbt+]*[wax+][rwaxbt+]*['"]/.test(mode))) continue;
    const literal = /^(['"])(.*)\1$/.exec(arg.trim());
    const violation = writeViolation(role, literal?.[2] ?? "", cwd);
    if (violation) return violation;
  }
  for (const m of code.matchAll(/(?:\bPath\(\s*(['"])([^'"\n]*)\1\s*\))?\.(?:write_text|write_bytes|touch|unlink|open(?=\(\s*['"][rwaxbt+]*[wax+]))\s*\(/g)) {
    const violation = writeViolation(role, m[2] ?? "", cwd);
    if (violation) return violation;
  }
  if (/\b(?:rename(?:Sync)?|replaceFile|move|copyFile(?:Sync)?|copyfile)\s*\(/.test(code)) {
    return "[role-guard] Use direct writes to designated records/ or scratch instead of moving files.";
  }
}

function checkContextCode(role: ActiveRole, code: string, shell: boolean, cwd: string) {
  if (role === "verifier" && /\b(?:sleep|setInterval|setTimeout|delay)\s*\(/.test(code)) return RUN_IN_BASH;
  const writes = scriptWrites(role, code, cwd);
  if (writes) return writes;
  const commands = shell ? [stripHeredocBodies(code)] : [];
  for (const m of code.matchAll(/\b(?:exec(?:File)?(?:Sync)?|spawn(?:Sync)?|system|popen|Popen|run|call|check_call|check_output|Command)\s*\(\s*\[?\s*((?:"[^"\n]*"|'[^'\n]*'|\x60[^\x60\n]*\x60)(?:\s*,\s*\[?\s*(?:"[^"\n]*"|'[^'\n]*'))*)/g)) {
    commands.push(m[1].replace(/['"]\s*,\s*\[?\s*['"]/g, " ").slice(1, -1));
  }
  if (/\b(?:pytest\.main|unittest\.main)\s*\(/.test(code)) commands.push("pytest");
  for (const command of commands) {
    const top = command
      .replace(/(^|[;&|\n])\s*(?:(?:headless-run|env|[A-Za-z_]\w*=\S+)\s+)+/g, "$1")
      .replace(/(^|[;&|\n])\s*(?:bash|sh|zsh|dash|ksh|fish)\s+-\w*c\s+(['"])(.*?)\2/g, "$1$3");
    const violation = checkBashCommandForRole(role, top) || shellWrites(role, top, cwd);
    if (violation) return violation;
    if (role === "verifier") {
      if (SCOUT_GATE_PATTERNS.some(({ re }) => re.test(top))) return RUN_IN_BASH;
    }
  }
}

export function checkBashCommandForRole(role: Exclude<GuardedRole, null>, command: string): string | null {
  const top = stripHeredocBodies(command);

  const mutation = mutatesGit(top) ? "mutating git command" : AST_REWRITE.test(top) ? "mutating ast-grep rewrite" : null;
  if (mutation) return `[role-guard:${role}] Read-only role; blocked ${mutation}. Return the action to the parent.`;
  if (role === "verifier") {
    if (VERIFIER_POLL_LOOP_RE.test(top) || VERIFIER_LONG_SLEEP_RE.test(top)) {
      return '[role-guard:verifier] Forbidden bash sleep polling loop (Rule 8). For >30s runs use ws.script.create(name, "cd <abs-dir> && <cmd>", "command", { cwd: ".", purpose: "oneOff" }) + ws.script.start(id) (autoMonitor.ok===true), then END TURN immediately.';
    }
    return null;
  }

  for (const { re, label } of SCOUT_GATE_PATTERNS) {
    if (re.test(top)) {
      return `[role-guard:scout] [ROUTE GATE EXECUTION TO TEST-RUNNER] via parent; blocked ${label}. Return static file:line evidence without running gates or mutating git state.`;
    }
  }
  return null;
}

const QUICKJS_FORBIDDEN_PATTERNS: Array<{ re: RegExp; hint: string }> = [
  {
    re: /\bBuffer\b/,
    hint: 'QuickJS sandbox has no "Buffer". For UTF-8 byte length use `unescape(encodeURIComponent(s)).length` or `s.length`.',
  },
  {
    re: /\bText(?:Encoder|Decoder)\b/,
    hint: 'QuickJS sandbox has no "TextEncoder/TextDecoder". For UTF-8 byte length use `unescape(encodeURIComponent(s)).length` or `s.length`.',
  },
  {
    re: /\bprocess\s*\./,
    hint: 'QuickJS sandbox has no "process". Use `ws.*` APIs or run shell checks via `bash`.',
  },
  {
    re: /\brequire\s*\(/,
    hint: 'QuickJS sandbox has no "require()". Use plain ES2020 JS and `ws.*` methods.',
  },
  {
    re: /\bconsole\s*\./,
    hint: 'QuickJS sandbox has no "console". Return a JSON value directly from the script instead.',
  },
  {
    re: /\bset(?:Timeout|Interval)\b/,
    hint: 'QuickJS sandbox has no timers. For >30s runs use `ws.script` + `autoMonitor` and end your turn.',
  },
  {
    re: /\bnodeRepl\b/,
    hint: 'QuickJS sandbox has no "nodeRepl". Return a plain JSON object directly from `workspace_api`.',
  },
];

// Detects absolute or parent-traversal `cwd` options inside ws.script / ws.host calls.
const ABSOLUTE_CWD_OPT_RE = /(?:\{|,)\s*cwd\s*:\s*(['"`])(?:\/|~|\.\.)[^'"`]*\1/;
const WS_EXEC_CALL_RE = /\bws\s*\.\s*(?:script|host)\b/;

const SHARED_FORBIDDEN_WS_PATTERNS: Array<{ re: RegExp; label: string }> = [
  {
    re: /\bws\s*\.\s*file\s*\.\s*(?:write|edit|editLines|append|create|delete|remove|unlink|rename|move|copy|mkdir)\b/,
    label: "mutating ws.file.*",
  },
  {
    re: /\bws\s*\.\s*git\s*\.\s*(?:commit|checkout|switch|reset|restore|rebase|merge|cherryPick|push|pull|apply|revert|add|rm|mv|stash|clean)\b/,
    label: "mutating ws.git.*",
  },
  { re: /\bws\s*\.\s*desktop\b/, label: "ws.desktop.*" },
  { re: /\bws\s*\.\s*browser\b/, label: "ws.browser.*" },
  { re: /\bws\s*\[/, label: "computed property access on ws[...]" },
  {
    re: /\{\s*[^}]*\b(?:file|host|desktop|browser|git|script)\b[^}]*\}\s*=\s*ws\b/,
    label: "destructuring guarded namespaces from ws",
  },
  { re: /=\s*ws\b(?!\s*\.)/, label: "aliasing ws object" },
  { re: /\b(?:eval|Function|Reflect)\b/, label: "dynamic code evaluation in workspace_api" },
];

const SCOUT_FORBIDDEN_WS_PATTERNS: Array<{ re: RegExp; label: string }> = [
  { re: /\bws\s*\.\s*file\b/, label: "ws.file.*" },
  { re: /\bws\s*\.\s*host\b/, label: "ws.host.*" },
  {
    re: /\bws\s*\.\s*script\s*\.\s*(?:create|start|run|restart|stop|delete)\b/,
    label: "ws.script.(create|start|run|restart|stop|delete)",
  },
];

export function checkWorkspaceApiPreflight(code: string, role?: ActiveRole): string | null {
  const scan = scanWorkspaceCode(code);
  if (!scan) {
    return `[role-guard:${role ?? "quickjs"}] Malformed or unsupported JavaScript in workspace_api call; use direct ES2020 ws.* calls.`;
  }
  const { executable } = scan;
  for (const { re, hint } of QUICKJS_FORBIDDEN_PATTERNS) {
    if (re.test(executable)) {
      return `[role-guard:quickjs] ${hint}`;
    }
  }
  if (WS_EXEC_CALL_RE.test(executable) && ABSOLUTE_CWD_OPT_RE.test(code)) {
    return '[role-guard:quickjs] `cwd` must be workspace-relative (e.g. `cwd: "."`). For auxiliary worktrees, pass `cwd: "."` and prefix `command` with `cd /abs/worktree && ...`.';
  }
  if (role === "scout") {
    for (const { re, label } of SCOUT_FORBIDDEN_WS_PATTERNS) {
      if (re.test(executable)) {
        return `[role-guard:scout] Scout is strictly read-only and cannot invoke ${label} inside workspace_api.`;
      }
    }
  }
  if (role) {
    for (const { re, label } of SHARED_FORBIDDEN_WS_PATTERNS) {
      if (re.test(executable)) {
        return `[role-guard:${role}] ${role === "scout" ? "Scout" : "Test Runner / Verifier"} cannot invoke ${label} inside workspace_api.`;
      }
    }
  }
  return null;
}

export default function roleGuard(pi: ExtensionAPI) {
  let activeRole: GuardedRole = null;
  let sessionId = "";

  function syncSession(ctx: ExtensionContext): void {
    const id = ctx.sessionManager?.getSessionId?.() ?? "";
    if (id !== sessionId) {
      sessionId = id;
      activeRole = null;
    }
  }

  const refreshRole = (_event: unknown, ctx: ExtensionContext) => {
    syncSession(ctx);
    activeRole = detectGuardedRole(ctx);
  };

  pi.on("session_start", refreshRole);
  pi.on("session_tree", refreshRole);

  pi.on("before_agent_start", (event, ctx) => {
    syncSession(ctx);
    const userPrompt = event.messageType === "user" ? event.prompt : undefined;
    activeRole = activeRole ?? detectGuardedRole(ctx, event.systemPrompt, userPrompt);
  });

  pi.on("tool_call", (event, ctx) => {
    syncSession(ctx);
    const role = activeRole ?? detectGuardedRole(ctx);
    if (!role) return;
    activeRole = role;

    const toolName = event.toolName;
    const input =
      event.input && typeof event.input === "object"
        ? (event.input as Record<string, unknown>)
        : {};

    if (toolName === "ws") {
      return {
        block: true,
        reason: `[role-guard:${role}] Tool "ws" does not exist; call "workspace_api" with { summary, code }.`,
      };
    }

    if (toolName === "write" || toolName === "edit") {
      const targetPath = String(input.path ?? input.file_path ?? "");
      const violation = checkFileWriteForRole(role, toolName, targetPath, ctx.cwd ?? process.cwd());
      if (violation) {
        return { block: true, reason: violation };
      }
      return;
    }

    if (toolName === "ctx_execute" || toolName === "ctx_batch") {
      const commands = toolName === "ctx_batch" ? input.commands : [input.code];
      const shell = toolName === "ctx_batch" || /^(?:shell|bash|sh|zsh|dash|ksh|fish|powershell|pwsh)$/i.test(String(input.language));
      if (!Array.isArray(commands)) return { block: true, reason: "Expected shell commands." };
      for (const command of commands) {
        const code = typeof command === "string" ? command : command?.command;
        if (typeof code !== "string") return { block: true, reason: "Expected a command string." };
        const violation = checkContextCode(role, code, shell, ctx.cwd);
        if (violation) return { block: true, reason: violation };
      }
      return;
    }

    if (toolName === "bash") {
      const cmd = typeof input.command === "string" ? input.command : "";
      const violation = checkBashCommandForRole(role, cmd);
      if (violation) {
        return { block: true, reason: violation };
      }
      return;
    }

    if (toolName === "workspace_api" || toolName.endsWith("__workspace_api")) {
      const code = typeof input.code === "string" ? input.code : "";
      const violation = checkWorkspaceApiPreflight(code, role);
      if (violation) {
        return { block: true, reason: violation };
      }
    }
  });
}
