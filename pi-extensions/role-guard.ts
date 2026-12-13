import os from "node:os";
import path from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export type GuardedRole = "verifier" | "scout" | null;

// Matches fallback specialist headers ONLY inside Intent's injected <specialist_role> block
// so already-running/resumed Verifier, Test Runner, and Scout threads are also protected before sentinel rollout.
const VERIFIER_FALLBACK_RE = /<specialist_role>[\s\S]{0,600}##\s+(?:Verifier|Test Runner)\b/;
const SCOUT_FALLBACK_RE = /<specialist_role>[\s\S]{0,600}##\s+Scout\b/;

// Strip JS comments and static string/template text while preserving `${...}` template expressions
// so prose inside ws.note.create(...) / ws.agent.reportToParent(...) never triggers false positives.
export function stripNonExecutableJs(code: string): string {
  const out: string[] = [];
  const templateBraceStack: number[] = [];
  let i = 0;
  const n = code.length;

  while (i < n) {
    const ch = code[i];
    const next = i + 1 < n ? code[i + 1] : "";

    if (ch === "/" && next === "/") {
      i += 2;
      while (i < n && code[i] !== "\n") i++;
      continue;
    }

    if (ch === "/" && next === "*") {
      i += 2;
      while (i + 1 < n && !(code[i] === "*" && code[i + 1] === "/")) i++;
      i += 2;
      out.push(" ");
      continue;
    }

    if (ch === "'" || ch === '"') {
      const quote = ch;
      out.push(quote, quote);
      i++;
      while (i < n) {
        if (code[i] === "\\") {
          i += 2;
          continue;
        }
        if (code[i] === quote) {
          i++;
          break;
        }
        i++;
      }
      continue;
    }

    if (ch === "`") {
      out.push("`");
      i++;
      while (i < n) {
        if (code[i] === "\\") {
          i += 2;
          continue;
        }
        if (code[i] === "`") {
          out.push("`");
          i++;
          break;
        }
        if (code[i] === "$" && i + 1 < n && code[i + 1] === "{") {
          out.push("${");
          templateBraceStack.push(0);
          i += 2;
          break;
        }
        i++;
      }
      continue;
    }

    if (templateBraceStack.length > 0) {
      if (ch === "{") {
        templateBraceStack[templateBraceStack.length - 1]++;
        out.push(ch);
        i++;
        continue;
      }
      if (ch === "}") {
        const depth = templateBraceStack[templateBraceStack.length - 1];
        if (depth === 0) {
          templateBraceStack.pop();
          out.push("}");
          i++;
          while (i < n) {
            if (code[i] === "\\") {
              i += 2;
              continue;
            }
            if (code[i] === "`") {
              out.push("`");
              i++;
              break;
            }
            if (code[i] === "$" && i + 1 < n && code[i + 1] === "{") {
              out.push("${");
              templateBraceStack.push(0);
              i += 2;
              break;
            }
            i++;
          }
          continue;
        }
        templateBraceStack[templateBraceStack.length - 1] = depth - 1;
        out.push(ch);
        i++;
        continue;
      }
    }

    out.push(ch);
    i++;
  }

  return out.join("");
}

function detectRoleInText(text: string): GuardedRole {
  if (text.includes("<!-- intent-guard:verifier-readonly -->")) return "verifier";
  if (text.includes("<!-- intent-guard:test-runner-readonly -->")) return "verifier";
  if (text.includes("<!-- intent-guard:scout-readonly -->")) return "scout";
  if (VERIFIER_FALLBACK_RE.test(text)) return "verifier";
  if (SCOUT_FALLBACK_RE.test(text)) return "scout";
  return null;
}

function detectRoleInContent(content: unknown): GuardedRole {
  if (typeof content === "string") {
    return detectRoleInText(content);
  }
  if (Array.isArray(content)) {
    for (const part of content) {
      if (part && typeof part === "object" && typeof (part as { text?: unknown }).text === "string") {
        const role = detectRoleInText((part as { text: string }).text);
        if (role) return role;
      }
    }
  }
  return null;
}

export function detectGuardedRole(
  ctx: ExtensionContext,
  systemPrompt?: string,
  userPrompt?: string,
): GuardedRole {
  const prompt = systemPrompt ?? ctx.getSystemPrompt?.() ?? "";
  const sysRole = detectRoleInText(prompt);
  if (sysRole) return sysRole;
  if (typeof userPrompt === "string") {
    const userRole = detectRoleInText(userPrompt);
    if (userRole) return userRole;
  }

  const entries = ctx.sessionManager?.getBranch?.();
  if (Array.isArray(entries)) {
    for (const entry of entries) {
      if (entry && typeof entry === "object" && (entry as { type?: unknown }).type === "message") {
        const msg = (entry as { message?: { role?: unknown; content?: unknown } }).message;
        if (msg && (msg.role === "user" || msg.role === "system")) {
          const role = detectRoleInContent(msg.content);
          if (role) return role;
        }
      }
    }
  }
  return null;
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
const MUTATIONS = [
  {
    re: /(?:^|[;&|\n])\s*git\s+(?:-C\s+\S+\s+)?(?:commit|checkout|switch|reset|restore|rebase|merge(?!-tree)|cherry-pick|push|pull|apply|revert|add|rm|mv|stash(?!\s+(?:list|show)\b)|clean)\b/m,
    label: "mutating git command",
  },
  {
    re: /(?:^|[;&|\n])\s*(?:ast-grep|sg)\b[^\n;&|]*(?:--update-all|--interactive|(?:\s|^)-(?:[A-Za-z]*[Ui]))(?=\s|$|[;&|])/m,
    label: "mutating ast-grep rewrite",
  },
];

type ActiveRole = Exclude<GuardedRole, null>;
const RUN_IN_BASH = "Run build/test gates via bash so headless-run wraps long suites; do not poll with sleep.";

function writeViolation(role: ActiveRole, target: string, cwd: string) {
  const path = target.trim().replace(/^(['"])(.*)\1$/, "$2")
    .replace(/^\$(?:TMPDIR|\{TMPDIR\})(?=\/)/, os.tmpdir());
  if (path === "/dev/null") return null;
  if (/[$\x60]/.test(path)) return "[role-guard] Use literal records/ or scratch write targets.";
  return checkFileWriteForRole(role, "write", path, cwd);
}

function shellWrites(role: ActiveRole, code: string, cwd: string) {
  // Skip quoted search strings containing >, not quoted redirection targets.
  for (const m of code.matchAll(/"[^"]*"|'[^']*'|>>?(?![>&])\s*("[^"]*"|'[^']*'|[^\s;&|]+)/g)) {
    if (!m[1]) continue;
    const violation = writeViolation(role, m[1], cwd);
    if (violation) return violation;
  }
  for (const m of code.matchAll(/(?:^|[;&|\n])\s*(tee|touch|rm|mv|cp|mkdir|truncate|unlink|sed|perl)\s+([^;&|\n]+)/g)) {
    const [, cmd, args] = m;
    const inPlace = cmd === "sed" || cmd === "perl";
    if (inPlace && !/(?:^|\s)-(?:[a-zA-Z]*i|-in-place)/.test(args)) continue;
    const paths = (args.match(/"[^"]*"|'[^']*'|[^\s]+/g) ?? []).filter(x => !x.startsWith("-"));
    for (const target of cmd === "cp" || inPlace ? paths.slice(-1) : paths) {
      const violation = writeViolation(role, target, cwd);
      if (violation) return violation;
    }
  }
}

function scriptWrites(role: ActiveRole, code: string, cwd: string) {
  // Require a literal destination for recognized write calls; computed paths
  // cannot establish that a write stays under the allowed roots.
  const writes = /\b(open(?:Sync)?|(?:writeFile|appendFile|unlink|rm|mkdir|truncate)(?:Sync)?|createWriteStream|writeTextFile|remove|rmdir|File\.write)\s*\(\s*([^,\n)]+)(?:,\s*([^,\n)]+))?/g;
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
  // Project common subprocess argv forms onto the same command checks as
  // shell, including execSync("…"), run(["…", "…"]) and spawn("…", ["…"]).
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
      if (MUTATIONS.some(({ re }) => re.test(top))) return "[role-guard] Mutating commands are forbidden.";
      if (SCOUT_GATE_PATTERNS.some(({ re }) => re.test(top))) return RUN_IN_BASH;
    }
  }
}

export function checkBashCommandForRole(role: Exclude<GuardedRole, null>, command: string): string | null {
  const top = stripHeredocBodies(command);

  if (role === "verifier") {
    if (VERIFIER_POLL_LOOP_RE.test(top) || VERIFIER_LONG_SLEEP_RE.test(top)) {
      return '[role-guard:verifier] Forbidden bash sleep polling loop (Rule 8). For >30s runs use ws.script.create(name, "cd <abs-dir> && <cmd>", "command", { cwd: ".", purpose: "oneOff" }) + ws.script.start(id) (autoMonitor.ok===true), then END TURN immediately.';
    }
    return null;
  }

  // Scout: block build/test gate execution and mutating git commands.
  for (const { re, label } of [...SCOUT_GATE_PATTERNS, ...MUTATIONS]) {
    if (re.test(top)) {
      return `[role-guard:scout] [ROUTE GATE EXECUTION TO VERIFIER] Scout is a 100% read-only static mapper; blocked ${label}. Return static file:line evidence without running gates or mutating git state.`;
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

export function checkWorkspaceApiPreflight(code: string): string | null {
  const executable = stripNonExecutableJs(code);
  for (const { re, hint } of QUICKJS_FORBIDDEN_PATTERNS) {
    if (re.test(executable)) {
      return `[role-guard:quickjs] ${hint}`;
    }
  }
  if (WS_EXEC_CALL_RE.test(executable) && ABSOLUTE_CWD_OPT_RE.test(code)) {
    return '[role-guard:quickjs] `cwd` must be workspace-relative (e.g. `cwd: "."`). For auxiliary worktrees, pass `cwd: "."` and prefix `command` with `cd /abs/worktree && ...`.';
  }
  return null;
}

export default function roleGuard(pi: ExtensionAPI) {
  let activeRole: GuardedRole = null;

  pi.on("session_start", (_event, ctx) => {
    activeRole = detectGuardedRole(ctx);
  });

  pi.on("before_agent_start", (event, ctx) => {
    const userPrompt = event.messageType === "user" ? event.prompt : undefined;
    activeRole = activeRole ?? detectGuardedRole(ctx, event.systemPrompt, userPrompt);
  });

  pi.on("tool_call", (event, ctx) => {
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
      const violation = checkWorkspaceApiPreflight(code);
      if (violation) {
        return { block: true, reason: violation };
      }
    }
  });
}
