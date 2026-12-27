// One process per replay. Workspace JavaScript is rendered for inspection by
// real guards only. Neither it nor any fixture shell input is evaluated.
import { spawnSync } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const root = process.argv[2];
const { role, extensions, state, steps, seed } = JSON.parse(readFileSync(0, "utf8"));
const read = file => readFileSync(join(root, file), "utf8");
const body = file => read(file).replace(/^---\n[\s\S]*?\n---\n/, "").trim();
const envelope = "<specialist_role>\n" + body("specialists/" + role + ".md") + "\n</specialist_role>";
const systemPrompt = read("AGENTS.md") + "\n" + envelope;
const branch = [], messages = [], trace = [];
const handlers = new Map();
const sources = new Map(), watches = new Set();
const notes = new Map(Object.entries(state.notes ?? {}));
const agents = new Map(Object.entries(state.agents ?? {}));
const scripts = new Map();
const pad = " ".repeat(state.padding ?? 0);
const final = { delivered: 0, writes: [], started: [], sent: [], wakes: [], compressed: [], clock: 0 };
let activeTools = ["workspace_api", "ctx_search", "compress", "write", "ctx_execute"];
const ctx = {
  cwd: "/checkout", model: state.model, getSystemPrompt: () => systemPrompt,
  getContextUsage: () => state.usage,
  sessionManager: { getBranch: () => branch, getSessionId: () => "session-" + seed },
};

function run(bin, args) {
  const p = spawnSync(bin, args, { encoding: "utf8", timeout: 5000, maxBuffer: 65536 });
  if (p.error || p.signal) throw p.error ?? Error(p.signal);
  return { code: p.status, stdout: p.stdout, stderr: p.stderr };
}

const pi = {
  on(event, handler) {
    if (!handlers.has(event)) handlers.set(event, []);
    handlers.get(event).push(handler);
  },
  getActiveTools: () => [...activeTools],
  setActiveTools: names => { activeTools = names; },
  appendEntry: (customType, data) => branch.push({ type: "custom", id: String(branch.length), customType, data }),
  async exec(bin, args) {
    if (!["which", "headless-hook"].includes(bin)) throw Error("unsupported Pi exec");
    return run(bin, args);
  },
};

async function emit(name, event) {
  for (const fn of handlers.get(name) ?? []) {
    const result = await fn(event, ctx);
    if (result?.block) return result;
    if (result) Object.assign(event, result);
  }
}

function index(event) {
  const raw = event.content[0].text;
  const size = Buffer.byteLength(raw);
  if (size <= 4096 || state.excludeTools?.includes(event.toolName)) return;
  const source = "s" + (sources.size + 1);
  sources.set(source, raw);
  event.content = [{ type: "text", text: 'Cut, ' + size + ' B. Call ctx_search({queries:["..."], source: "' + source + '"})' }];
}

for (const name of extensions) {
  const mod = await import(pathToFileURL(join(root, "pi-extensions", name + ".ts")));
  await mod.default(pi);
  if (name === "puck-pre-capture") pi.on("tool_result", index);
}
if (steps.some(([op]) => op === "hook")) {
  const mod = await import(pathToFileURL(join(root, "tools/headless-exec/pi-package/z-headless-exec.ts")));
  await mod.default(pi);
}
await emit("session_start", {});
await emit("before_agent_start", { systemPrompt, prompt: envelope, messageType: "user", systemPromptOptions: { sections: {} } });

async function hook() {
  // Only fixed argv; do not pass the rewrite to a shell.
  const rewrite = async command => {
    const event = { toolName: "bash", input: { command } };
    await emit("tool_call", event);
    return event.input.command;
  };
  const command = await rewrite("cargo test");
  const second = await rewrite(command);
  const direct = run("cargo", ["test"]);
  const args = command.split(" ");
  const wrapped = args[0] === "headless-run" && args.slice(-2).join(" ") === "cargo test"
    && args.every(x => /^(headless-run|--idle-timeout|--wall-timeout|[0-9]+|--|rtk|cargo|test)$/.test(x))
    ? run(args[0], args.slice(1)) : null;
  return { command, second, stable: command === second, direct, wrapped,
    wraps: args.filter(x => x === "headless-run").length, rtk: args.includes("rtk") };
}

async function probeUrlPreserve(cmd) {
  const full = join(root, "pi-extensions/gemini-url-preserve.ts");
  const mod = await import(pathToFileURL(full).href);
  if (typeof mod.restoreStream !== "function") {
    throw new Error("gemini-url-preserve.ts does not export restoreStream");
  }
  const chunks = Array.isArray(cmd.chunks) ? cmd.chunks : [];
  const fullRaw = chunks.join("");
  async function* source() {
    let acc = "";
    for (const delta of chunks) {
      acc += delta;
      yield {
        type: "text_delta",
        contentIndex: 0,
        delta,
        partial: { role: "assistant", content: [{ type: "text", text: acc }] },
      };
    }
    yield {
      type: "text_end",
      contentIndex: 0,
      content: fullRaw,
      partial: { role: "assistant", content: [{ type: "text", text: fullRaw }] },
    };
    yield {
      type: "done",
      message: { role: "assistant", content: [{ type: "text", text: fullRaw }] },
    };
  }
  let streamedText = "";
  let endText = "";
  let doneText = "";
  for await (const ev of mod.restoreStream(source())) {
    if (ev.type === "text_delta") streamedText += ev.delta;
    if (ev.type === "text_end") endText = ev.content;
    if (ev.type === "done") {
      doneText = ev.message.content.filter((p) => p.type === "text").map((p) => p.text).join("");
    }
  }
  return { ok: true, streamedText, endText, doneText };
}

const json = JSON.stringify;
const fail = error => ({ error });
function render(op, args) {
  const values = args.map(x => {
    if (!x || typeof x !== "object" || Array.isArray(x)) return json(x);
    const entries = Object.entries(x).map(([key, value]) =>
      (/^[a-zA-Z]+$/.test(key) ? key : json(key)) + ":" + json(value));
    return "{" + entries.join(",") + "}";
  });
  if (op === "ws.indirectDelegate") return "const opts=" + values[0] + "; return await ws.agent.delegate(opts);";
  if (op === "quickjs.TextEncoder") return "return new TextEncoder().encode(" + values[0] + ").length;";
  if (op === "quickjs.nodeRepl") return "nodeRepl.write(" + values[0] + ");";
  if (op === "quickjs.bytes") return "return unescape(encodeURIComponent(" + values[0] + ")).length;";
  return "return await " + op + "(" + values.join(",") + ");";
}

function execute(op, args) {
  const [a, b, , options] = args;
  switch (op) {
    case "quickjs.nodeRepl":
    case "quickjs.TextEncoder": return fail(op.split(".")[1] + " is not defined");
    case "quickjs.bytes": return { bytes: Buffer.byteLength(a), units: a.length, fits: Buffer.byteLength(a) <= state.budget };
    case "ws.task.getMyTask":
      return a && Object.hasOwn(state.tasks, a) ? { id: a, task: state.tasks[a] } : fail("invalid taskNoteId");
    case "ws.note.create": {
      if (typeof a !== "string" || typeof b !== "string") return fail("expected positional title and content");
      const id = "note-" + (notes.size + 1);
      notes.set(id, b);
      return { id };
    }
    case "ws.note.read": return notes.has(a) ? { content: notes.get(a) + (a === state.padNote ? pad : "") } : fail("unknown note");
    case "ws.script.create": {
      if (/^(\/|~)|(^|\/)\.\.(\/|$)/.test(options.cwd)) return fail("cwd must be workspace-relative");
      const id = "script-" + (scripts.size + 1);
      scripts.set(id, { name: a, command: b });
      return { id };
    }
    case "ws.script.start":
      if (!scripts.has(a)) return fail("unknown scriptId");
      final.started.push(a);
      return { autoMonitor: { ok: true }, scriptId: a };
    case "ws.agent.create":
    case "ws.indirectDelegate":
    case "ws.agent.delegate": {
      const create = op === "ws.agent.create";
      const opts = create ? args[2] : a;
      if (create && "skipAutoCommit" in opts) return fail("skipAutoCommit requires delegate");
      if (opts.model?.includes(":")) return fail("-32602: compound model");
      if (!create && !Object.hasOwn(state.tasks ?? {}, opts.taskNoteId)) return fail("unknown taskNoteId");
      if ([...agents.values()].some(x => x.taskNoteId && x.taskNoteId === opts.taskNoteId)) return fail("assigned");
      const id = "agent-00000000-0000-4000-8000-" + String(agents.size + 1).padStart(12, "0");
      const profile = state.profiles?.[opts.specialist];
      const binding = opts.model ? { model: opts.model, provider: opts.provider } : profile;
      agents.set(id, { ...opts, ...binding, status: "running" });
      return { ok: true, id, specialist: opts.specialist, topLevel: !!opts.topLevel, ...binding };
    }
    case "ws.agent.retire":
      if ([...agents.values()].some(x => !x.topLevel && x.status === "running")) return fail("busy");
      final.retired = true;
      return { ok: true, retired: true, agentId: "agent-00000000-0000-4000-8000-000000000000", retiredAt: new Date(final.clock).toISOString() };
    case "ws.agent.status": return structuredClone(agents.get(a)) ?? fail("unknown agent");
    case "ws.agent.watch":
    case "ws.agent.send": {
      const agent = agents.get(a);
      if (!agent || agent.status === "retired") return fail("unavailable or retired");
      if (op === "ws.agent.watch") {
        if (agent.status === "idle" && !agent.pendingMonitors) return fail("already idle");
        watches.add(a);
        return { watching: a };
      }
      if (agent.quota) return fail("usage limit");
      final.sent.push(a);
      return { sent: a };
    }
    case "meta_skill__search":
    case "meta_skill__show":
    case "meta_skill__load": {
      const ids = readdirSync(join(root, "skills"), { withFileTypes: true })
        .filter(entry => entry.isDirectory() && !state.missing?.includes(entry.name)).map(entry => entry.name).sort();
      if (op === "meta_skill__search") return { ids: ids.filter(id => id.includes(a.query)) };
      if (!a.skill) return fail("missing required skill");
      if (!ids.includes(a.skill)) return fail("skill not found");
      const dir = "skills/" + a.skill;
      const content = body(dir + "/SKILL.md");
      return { id: a.skill, dir, ...(op === "meta_skill__load" ? { content } : {}) };
    }
    case "ctx_execute":
      if (typeof a.summary !== "boolean") return fail("summary must be boolean");
      return { ...state.execution, output: (state.execution.output ?? "") + pad };
    case "ctx_search": {
      const raw = sources.get(a.source);
      return raw ? { matches: a.queries.filter(q => raw.includes(q)) } : fail("unknown source");
    }
    case "compress": {
      const key = a.start + ":" + a.end;
      const outcome = state.outcomes?.[key]?.shift();
      if (outcome) return fail(outcome);
      final.compressed.push(key);
      return { compressed: key };
    }
    case "write":
      final.writes.push(a.path);
      return { path: a.path };
    default: throw Error("unsupported operation " + op);
  }
}

function resolve(value) {
  if (typeof value === "string" && value.startsWith("$")) {
    const found = value.slice(1).split(".").reduce((x, k) => Object.hasOwn(x, k) ? x[k] : undefined, trace);
    if (found === undefined) throw Error("unresolved reference " + value);
    return found;
  }
  if (Array.isArray(value)) return value.map(resolve);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, resolve(v)]));
  return value;
}

async function turn([op, ...params]) {
  const args = resolve(params);
  if (op === "hook") return hook();
  if (op === "url") return probeUrlPreserve({ chunks: args[0] });
  if (op === "context") {
    const event = { messages: structuredClone(messages) };
    await emit("context", event);
    return { texts: event.messages.filter(m => m.role === "toolResult").map(m => m.content[0].text) };
  }
  if (op === "wake") {
    const [id, elapsed, status] = args;
    final.clock += elapsed;
    if (watches.delete(id)) {
      Object.assign(agents.get(id), { status, pendingMonitors: 0 });
      final.wakes.push(id);
    }
    return { time: final.clock, status: agents.get(id).status };
  }
  const workspace = op.startsWith("ws.") || op.startsWith("quickjs.");
  const toolName = workspace ? "workspace_api" : op;
  const input = workspace ? { code: render(op, args), summary: op } : args[0];
  const toolCallId = "call-" + trace.length;
  const call = { toolName, input, toolCallId };
  const denied = await emit("tool_call", call);
  if (denied) return { blocked: true, reason: denied.reason, delivered: false };
  final.delivered++;
  if (workspace && input.code !== render(op, args)) throw Error("cannot replay modified workspace code");
  const result = execute(op, workspace ? args : [input]);
  const event = { ...call, isError: !!result.error, content: [{ type: "text", text: json(result) }], structuredContent: result };
  await emit("tool_result", event);
  messages.push({ role: "assistant", content: [{ type: "toolCall", name: toolName, id: toolCallId, arguments: input }] },
    { role: "toolResult", toolName, toolCallId, content: event.content, isError: event.isError });
  return { blocked: false, delivered: true, result, error: event.isError, text: event.content[0].text };
}

for (const step of steps) {
  trace.push({ op: step[0], ...await turn(step) });
  if (Buffer.byteLength(json(trace)) > 65536) throw Error("trace exceeds 64 KiB");
}
Object.assign(final, { sources: [...sources.keys()], notes: notes.size, agents: Object.fromEntries(agents),
  scripts: scripts.size, watches: [...watches] });
const output = json({ trace, final });
if (Buffer.byteLength(output) > 65536) throw Error("result exceeds 64 KiB");
process.stdout.write(output);
