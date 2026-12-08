import { isUtf8 } from "node:buffer";

type Obj = Record<string, unknown>;
const record = (v: unknown): v is Obj =>
  v !== null && typeof v === "object" && !Array.isArray(v);
type Span = { start: number; end: number };
type Edit = Span & { text: string };
type Member = Span & { key: string };

// JSON.parse validates the line. Locate spans only to edit hints, never reserialize
// unrelated payloads (including sibling batch messages and large JSON numbers).
const space = (s: string, i: number) => {
  while (/\s/.test(s[i] ?? "")) i++;
  return i;
};
function endOf(s: string, i: number): number {
  let depth = 0;
  for (; i < s.length; i++) {
    const c = s[i];
    if (c === '"') {
      while (++i < s.length && s[i] !== '"') if (s[i] === "\\") i++;
    } else if (c === "{" || c === "[") depth++;
    else if (c === "}" || c === "]") {
      if (!depth) break;
      depth--;
    } else if (!depth && (c === "," || /\s/.test(c!))) break;
  }
  return i;
}
function members(s: string, start: number): Member[] {
  const object = s[start] === "{",
    result: Member[] = [];
  let i = space(s, start + 1);
  while (s[i] !== "]" && s[i] !== "}") {
    let key = "";
    if (object) {
      const first = i;
      while (s[++i] !== '"') if (s[i] === "\\") i++;
      key = JSON.parse(s.slice(first, ++i));
      i = space(s, space(s, i) + 1);
    }
    const end = endOf(s, i);
    result.push({ key, start: i, end });
    i = space(s, end);
    if (s[i] !== ",") break;
    i = space(s, i + 1);
  }
  return result;
}
function field(s: string, start: number, key: string) {
  // JSON.parse uses the last occurrence of a duplicate key.
  return members(s, start)
    .reverse()
    .find((m) => m.key === key);
}
// Keep numeric IDs distinct even outside IEEE-754 precision. Equivalent decimal
// spellings (e.g. 1.50 and 15e-1) still correlate; string IDs are separate.
function numericKey(raw: string): string {
  const [mantissa, exponent] = raw.toLowerCase().split("e");
  const [whole, fraction = ""] = mantissa!.replace("-", "").split(".");
  const digits = (whole + fraction).replace(/^0+/, "");
  if (!digits) return "n:0";
  const coeff = digits.replace(/0+$/, "");
  const power =
    BigInt(exponent ?? "0") +
    BigInt(digits.length - coeff.length - fraction.length);
  return "n:" + (raw.startsWith("-") ? "-" : "") + coeff + "e" + power;
}
function hintChanges(
  tool: unknown,
  names: Set<string>,
  auto: boolean,
): Obj | undefined {
  if (!record(tool) || typeof tool.name !== "string") return;
  const a = tool.annotations;
  if (a !== undefined && !record(a)) return;
  if (a?.destructiveHint === true) return;
  if (names.has(tool.name))
    return { readOnlyHint: true, destructiveHint: false };
  if (auto && a?.readOnlyHint === true && a.destructiveHint === undefined)
    return { destructiveHint: false };
}
function editsForTool(
  s: string,
  span: Span,
  tool: Obj,
  hints: Obj,
  edits: Edit[],
) {
  const ann = field(s, span.start, "annotations");
  if (!ann) {
    edits.push({
      start: span.end - 1,
      end: span.end - 1,
      text: ',"annotations":' + JSON.stringify(hints),
    });
    return;
  }
  const props = members(s, ann.start),
    additions: string[] = [];
  for (const [key, value] of Object.entries(hints)) {
    if ((tool.annotations as Obj)[key] === value) continue;
    const old = props.filter((p) => p.key === key).pop();
    if (old) edits.push({ ...old, text: String(value) });
    else additions.push(JSON.stringify(key) + ":" + value);
  }
  if (additions.length)
    edits.push({
      start: ann.end - 1,
      end: ann.end - 1,
      text: (props.length ? "," : "") + additions.join(","),
    });
}

export class Protocol {
  private readonly pending = new Set<string>();
  constructor(
    private names: Set<string>,
    private auto: boolean,
  ) {}
  line(bytes: Buffer, outbound: boolean): Buffer {
    if ((!outbound && !this.pending.size) || !isUtf8(bytes)) return bytes;
    const s = bytes.toString("utf8");
    let root: unknown;
    try {
      root = JSON.parse(s);
    } catch {
      return bytes;
    }
    const edits: Edit[] = [];
    const visit = (m: unknown, start: number) => {
      if (
        !record(m) ||
        m.jsonrpc !== "2.0" ||
        (typeof m.id !== "string" && typeof m.id !== "number")
      )
        return;
      const span = typeof m.id === "number" ? field(s, start, "id") : undefined;
      const id = span ? numericKey(s.slice(span.start, span.end)) : "s:" + m.id;
      if (outbound) {
        if (m.method === "tools/list") this.pending.add(id);
        else if (typeof m.method === "string") this.pending.delete(id);
        return;
      }
      if (
        "method" in m ||
        !("result" in m || "error" in m) ||
        !this.pending.delete(id)
      )
        return;
      if ("error" in m || !record(m.result) || !Array.isArray(m.result.tools))
        return;
      const changes = m.result.tools.map((t) =>
        hintChanges(t, this.names, this.auto),
      );
      if (!changes.some(Boolean)) return;
      const result = field(s, start, "result")!,
        tools = field(s, result.start, "tools")!;
      const spans = members(s, tools.start),
        list = m.result.tools;
      changes.forEach((h, i) => {
        if (h) editsForTool(s, spans[i]!, list[i], h, edits);
      });
    };
    const start = space(s, 0);
    if (Array.isArray(root))
      members(s, start).forEach((span, i) => visit(root[i], span.start));
    else visit(root, start);
    if (!edits.length) return bytes;
    const pieces: string[] = [];
    let at = 0;
    for (const edit of edits.sort((a, b) => a.start - b.start)) {
      pieces.push(s.slice(at, edit.start), edit.text);
      at = edit.end;
    }
    pieces.push(s.slice(at));
    return Buffer.from(pieces.join(""));
  }
}
