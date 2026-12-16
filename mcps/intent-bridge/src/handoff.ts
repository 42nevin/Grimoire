import { createHash } from "node:crypto";
import { z } from "zod";
import { DEFAULT_MAX_REPORT_CHARS, MAX_MCP_RESULT_CHARS } from "./config.js";

export const HANDOFF_TAG = "gemini-handoff";
export const HANDOFF_STATUSES = ["in_progress", "complete", "blocked"] as const;
export type HandoffStatus = (typeof HANDOFF_STATUSES)[number];

export const CLOSED_TASK_STATUSES: ReadonlySet<string> = new Set([
  "complete",
  "cancelled",
]);

const NOTE_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const AGENT_ID_RE =
  /^agent-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const scopedInputError = "BAD_INPUT: invalid scoped note arguments";
const scopedId = z.string({ message: scopedInputError })
  .regex(NOTE_ID_RE, scopedInputError);
export const noteAccessSchema = z.object({
  handoffId: scopedId,
  noteId: scopedId,
  claimToken: z.string({ message: scopedInputError }).uuid(scopedInputError),
}).strict(scopedInputError);

export const noteAppendSchema = (maxChars: number) => noteAccessSchema.extend({
  markdown: z.string({ message: scopedInputError }).min(1, scopedInputError).max(maxChars, scopedInputError),
});
export type NoteAccessInput = z.infer<typeof noteAccessSchema>;

export const MAX_BATCH_TOTAL_CHARS = 400_000;
// A UTF-16 code unit takes at most three UTF-8 bytes (a pair takes four).
export const MAX_READ_FETCH_BYTES = 3 * MAX_BATCH_TOTAL_CHARS;
const MAX_BATCH_IDS = 64;
export const noteBatchSchema = noteAccessSchema.omit({ noteId: true }).extend({
  noteIds: z.array(scopedId).max(MAX_BATCH_IDS, scopedInputError)
    .refine((ids) => new Set(ids).size === ids.length, scopedInputError).optional(),
  totalMaxChars: z.number().int().positive().max(MAX_BATCH_TOTAL_CHARS).optional(),
}).strict(scopedInputError);
export type NoteBatchInput = z.infer<typeof noteBatchSchema>;

export const mcpTextResult = (text: string) => ({ content: [{ type: "text" as const, text }] });

// The payload is itself a JSON string inside the MCP result. Its quotes and
// backslashes escape again; only count a fragment's characters, not its delimiters.
export const escapedUnits = (fragment: string) => JSON.stringify(fragment).length - 2;

const planSchema = noteBatchSchema.pick({ totalMaxChars: true }).extend({
  notes: z.array(z.object({
    noteId: scopedId, content: z.string(), contentTruncated: z.literal(false).optional(),
  }).strict()).min(1),
  maxOutputChars: z.number().int().positive().optional(),
  maxResultChars: z.number().int().positive().optional(),
});

/** Partition frozen inputs in grant order. Never emit note bodies or authorize access. */
export function planReads(input: unknown, outputLimit: number) {
  const { notes, totalMaxChars = MAX_BATCH_TOTAL_CHARS,
    maxOutputChars = outputLimit, maxResultChars = MAX_MCP_RESULT_CHARS } = planSchema.parse(input);
  const resultCap = Math.min(maxResultChars, MAX_MCP_RESULT_CHARS);
  const cap = Math.min(maxOutputChars, outputLimit, resultCap);
  const seen = new Set<string>();
  const empty = JSON.stringify({ notes: [] });
  const emptyResult = JSON.stringify(mcpTextResult(empty)).length;
  const batches: { noteIds: string[]; rawChars: number; outputChars: number; resultChars: number }[] = [];
  for (const note of notes) {
    const { noteId } = note;
    if (seen.has(noteId)) throw Error("Duplicate note ID");
    seen.add(noteId);
    const content = redactClaimMarkers(note.content);
    const row = JSON.stringify({ noteId, content, truncated: false });
    const wrapped = escapedUnits(row);
    if (Buffer.byteLength(note.content) > MAX_READ_FETCH_BYTES ||
        content.length > totalMaxChars || empty.length + row.length > cap ||
        emptyResult + wrapped > resultCap)
      throw Error("Note cannot fit in one read");
    let batch = batches.at(-1);
    if (!batch || batch.noteIds.length === MAX_BATCH_IDS ||
        batch.rawChars + content.length > totalMaxChars || batch.outputChars + 1 + row.length > cap ||
        batch.resultChars + 1 + wrapped > resultCap) {
      batch = { noteIds: [], rawChars: 0, outputChars: empty.length, resultChars: emptyResult };
      batches.push(batch);
    }
    const comma = batch.noteIds.length ? 1 : 0;
    batch.outputChars += row.length + comma;
    batch.resultChars += wrapped + comma;
    batch.rawChars += content.length;
    batch.noteIds.push(noteId);
  }
  return batches;
}

export interface ApprovedNotesGrants {
  readonly read: Set<string>;
  readonly append: Set<string>;
}

export type ApprovedNotesInspection =
  | { readonly ok: true; readonly grants: ApprovedNotesGrants }
  | { readonly ok: false; readonly error: string };

interface ExtractedFrontmatter {
  readonly lines: string[];
  readonly body: string;
}

/** Extract a closed leading `---` frontmatter block before any handoff report heading. */
function extractLeadingFrontmatter(content: string): ExtractedFrontmatter | null {
  const normalized = content.replace(/\r\n/g, "\n");
  const lines = normalized.split("\n");
  if (lines[0] !== "---") return null;
  let end = -1;
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i]!;
    if (/^\s*##\s+Gemini Handoff Report\b/i.test(line)) return null;
    if (line === "---") {
      end = i;
      break;
    }
  }
  if (end < 0) return null;
  const body = lines.slice(end + 1).join("\n").replace(/^\n+/, "");
  return { lines: lines.slice(1, end), body };
}

/** Validate closed leading frontmatter note grants and return explicit diagnostics on malformed headers. */
export function inspectApprovedNotes(content: string): ApprovedNotesInspection {
  const extracted = extractLeadingFrontmatter(content);
  if (!extracted) {
    return { ok: false, error: "missing or unclosed leading YAML frontmatter block" };
  }
  const read = new Set<string>();
  const append = new Set<string>();
  const seen = new Set<string>();
  for (const line of extracted.lines) {
    if (/^[ \t]*(?:#.*)?$/.test(line)) continue;
    const field = /^([A-Za-z][A-Za-z0-9_-]*)[ \t]*:[ \t]*(.*)$/.exec(line);
    if (!field) {
      return { ok: false, error: `malformed frontmatter field line: ${line.trim()}` };
    }
    const key = field[1]!;
    const value = field[2]!;
    const normalized = key.toLowerCase();
    if (seen.has(normalized)) {
      return { ok: false, error: `duplicate frontmatter key '${normalized}'` };
    }
    seen.add(normalized);
    const grant = normalized === "approved_read_notes" ? read
      : normalized === "approved_append_notes" ? append : null;
    if (!grant) continue;
    if (key !== normalized) {
      return { ok: false, error: `grant key '${key}' must be lowercase '${normalized}'` };
    }
    if (value.trim() === "") continue;
    for (const id of value.split(",").map((part) => part.trim())) {
      if (!NOTE_ID_RE.test(id)) {
        return { ok: false, error: `invalid note ID '${id}' in '${normalized}'` };
      }
      if (grant.has(id)) {
        return { ok: false, error: `duplicate note ID '${id}' in '${normalized}'` };
      }
      grant.add(id);
    }
  }
  return { ok: true, grants: { read, append } };
}

/** Read only a closed, flat, leading header; absence or malformed declarations grant nothing. */
export function parseApprovedNotes(content: string): ApprovedNotesGrants | null {
  const result = inspectApprovedNotes(content);
  return result.ok ? result.grants : null;
}

export function isNoteAppendMarkdown(markdown: string): boolean {
  return !/\0|[\uD800-\uDFFF]/u.test(markdown) &&
    !/<!--\s*intent-bridge-(?:claim|report-start)\b|@@@[ \t]*task\b/i.test(markdown);
}

export interface HandoffFrontmatter {
  readonly ownerAgentIdRaw?: string;
  readonly ownerAgentId: string | null;
  readonly workspaceFolder?: string;
  readonly status?: string;
  readonly approvedNotesError?: string;
}

export interface ParsedHandoffContent {
  readonly frontmatter: HandoffFrontmatter;
  readonly acceptanceCriteria: string[];
  readonly body: string;
}

export interface OwnerAgentResolution {
  readonly ownerAgentId: string | null;
  readonly source: "frontmatter" | "task_metadata" | "none";
}

export interface TruncatedTextResult {
  readonly text: string;
  readonly truncated: boolean;
  readonly originalChars: number;
}

/** Validate a handoff note ID and explicitly reject the workspace spec note. */
export function validateNoteId(noteId: string): string {
  const trimmed = noteId.trim();
  if (trimmed.toLowerCase() === "spec") {
    throw new Error("The workspace 'spec' note cannot be used as a handoff note.");
  }
  if (!NOTE_ID_RE.test(trimmed)) {
    throw new Error(
      `Invalid noteId '${noteId}': must be 1-128 characters matching [A-Za-z0-9._-].`,
    );
  }
  return trimmed;
}

/** Validate canonical Intent `agent-{uuid}` identifiers; returns null otherwise. */
export function validateAgentId(id: string | undefined | null): string | null {
  if (typeof id !== "string") {
    return null;
  }
  const trimmed = id.trim();
  return AGENT_ID_RE.test(trimmed) ? trimmed : null;
}

/** Resolve workspace working directory from worktreePath or plain-folder repositoryPath. */
export function resolveWorkspaceFolder(ws: {
  worktreePath?: string | null;
  repositoryPath?: string | null;
}): string | null {
  const worktree = ws.worktreePath?.trim();
  if (worktree && worktree.length > 0) {
    return worktree;
  }
  const repo = ws.repositoryPath?.trim();
  if (repo && repo.length > 0) {
    return repo;
  }
  return null;
}

function stripMatchingQuotes(value: string): string {
  const trimmed = value.trim();
  if (
    trimmed.length >= 2 &&
    ((trimmed.startsWith('"') && trimmed.endsWith('"')) ||
      (trimmed.startsWith("'") && trimmed.endsWith("'")))
  ) {
    return trimmed.slice(1, -1).trim();
  }
  return trimmed;
}

function extractAcceptanceCriteria(body: string): string[] {
  const lines = body.replace(/\r\n/g, "\n").split("\n");
  const items: string[] = [];
  let inSection = false;
  let sectionLevel = 0;

  for (const rawLine of lines) {
    const headingMatch = rawLine.match(/^(#{1,6})\s+(.+?)\s*$/);
    if (headingMatch) {
      const level = headingMatch[1]!.length;
      const title = headingMatch[2]!.trim().toLowerCase();
      if (/^acceptance\s+criteria\b/.test(title)) {
        inSection = true;
        sectionLevel = level;
        continue;
      }
      if (inSection && level <= sectionLevel) {
        inSection = false;
      }
      continue;
    }

    if (!inSection) {
      continue;
    }

    const bulletMatch = rawLine.match(
      /^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX/]\]\s*)?(.+?)\s*$/,
    );
    if (bulletMatch && bulletMatch[1]) {
      const cleaned = bulletMatch[1].trim();
      if (cleaned.length > 0) {
        items.push(cleaned);
      }
    }
  }

  return items;
}

/** Parse optional YAML frontmatter and Acceptance Criteria list from handoff markdown. */
export function parseHandoffContent(content: string): ParsedHandoffContent {
  const normalized = content.replace(/\r\n/g, "\n");
  const extracted = extractLeadingFrontmatter(normalized);
  let body = normalized;
  let ownerAgentIdRaw: string | undefined;
  let workspaceFolder: string | undefined;
  let status: string | undefined;
  let approvedNotesError: string | undefined;

  if (extracted) {
    body = extracted.body;
    const grantCheck = inspectApprovedNotes(normalized);
    if (!grantCheck.ok) {
      approvedNotesError = grantCheck.error;
    }

    for (const rawLine of extracted.lines) {
      const line = rawLine.trim();
      if (line.length === 0 || line.startsWith("#")) {
        continue;
      }
      const colonIdx = line.indexOf(":");
      if (colonIdx <= 0) {
        continue;
      }
      const key = line.slice(0, colonIdx).trim().toLowerCase();
      const val = stripMatchingQuotes(line.slice(colonIdx + 1));
      if (val.length === 0) {
        continue;
      }

      if (key === "owner_agent_id" || key === "owneragentid") {
        ownerAgentIdRaw = val;
      } else if (
        key === "workspace_folder" ||
        key === "workspacefolder" ||
        key === "target_folder" ||
        key === "targetfolder"
      ) {
        workspaceFolder = val;
      } else if (key === "status") {
        status = val;
      }
    }
  }

  return {
    frontmatter: {
      ...(ownerAgentIdRaw !== undefined ? { ownerAgentIdRaw } : {}),
      ownerAgentId: validateAgentId(ownerAgentIdRaw),
      ...(workspaceFolder !== undefined ? { workspaceFolder } : {}),
      ...(status !== undefined ? { status } : {}),
      ...(approvedNotesError !== undefined ? { approvedNotesError } : {}),
    },
    acceptanceCriteria: extractAcceptanceCriteria(body),
    body,
  };
}

/** Merge daemon task metadata acceptanceCriteria with markdown checklist items without duplicates. */
export function mergeAcceptanceCriteria(
  taskMetaCriteria: unknown,
  parsedCriteria: readonly string[],
): string[] {
  const seen = new Set<string>();
  const merged: string[] = [];

  const pushUnique = (candidate: string) => {
    const trimmed = candidate.trim();
    if (trimmed.length > 0 && !seen.has(trimmed)) {
      seen.add(trimmed);
      merged.push(trimmed);
    }
  };

  if (Array.isArray(taskMetaCriteria)) {
    for (const item of taskMetaCriteria) {
      if (typeof item === "string") {
        pushUnique(item);
      } else if (item && typeof item === "object") {
        const record = item as Record<string, unknown>;
        if (typeof record.text === "string") {
          pushUnique(record.text);
        } else if (typeof record.description === "string") {
          pushUnique(record.description);
        }
      }
    }
  } else if (typeof taskMetaCriteria === "string") {
    for (const line of taskMetaCriteria.split(/\r?\n/)) {
      pushUnique(line.replace(/^\s*[-*+]\s*(?:\[[ xX/]\]\s*)?/, ""));
    }
  }

  for (const item of parsedCriteria) {
    pushUnique(item);
  }

  return merged;
}

/** Resolve owning Intent agent from frontmatter first, or a unique task assignee second. */
export function resolveOwnerAgent(
  parsedOwnerAgentId: string | null,
  assignedAgentIds: unknown,
): OwnerAgentResolution {
  const frontmatterId = validateAgentId(parsedOwnerAgentId);
  if (frontmatterId) {
    return { ownerAgentId: frontmatterId, source: "frontmatter" };
  }

  if (Array.isArray(assignedAgentIds)) {
    const validIds = assignedAgentIds
      .map((id) => (typeof id === "string" ? validateAgentId(id) : null))
      .filter((id): id is string => id !== null);
    const uniqueIds = [...new Set(validIds)];
    if (uniqueIds.length === 1 && uniqueIds[0]) {
      return { ownerAgentId: uniqueIds[0], source: "task_metadata" };
    }
  }

  return { ownerAgentId: null, source: "none" };
}

function canonicalReport(markdown: string, maxChars: number): string {
  if (markdown.includes("\0")) throw Error("Report markdown must not contain NUL bytes.");
  if (/[\uD800-\uDFFF]/u.test(markdown)) throw Error("Report markdown must be valid Unicode.");
  const trimmed = markdown.replace(/\r\n?/g, "\n").trim();
  if (!trimmed) throw Error("Report markdown must not be empty.");
  if (trimmed.length > maxChars)
    throw Error(`Report markdown exceeds maximum allowed length (${trimmed.length} > ${maxChars} chars).`);
  if (hasClaimMarker(trimmed)) throw Error("Report contains a reserved claim marker.");
  return trimmed;
}

const reportHash = (canonical: string) => createHash("sha256").update(canonical).digest("hex");

export function prepareReportAppend(markdown: string, maxChars: number, now: Date, claimToken?: string) {
  const report = canonicalReport(markdown, maxChars);
  const heading = reportHeading(now.toISOString());
  const sha256 = reportHash(report);
  const formatted = claimToken
    ? heading + reportStart(claimToken) + "\n" + report + "\n" + claimMarker(claimToken, sha256) + "\n"
    : heading + report + "\n";
  return { sha256, formatted };
}

export const formatReportAppend = (markdown: string, maxChars = DEFAULT_MAX_REPORT_CHARS, now = new Date(), claimToken?: string) =>
  prepareReportAppend(markdown, maxChars, now, claimToken).formatted;

const reportHeading = (iso: string) => `\n\n## Gemini Handoff Report (${iso})\n\n`;
const reportStart = (token: string) => `<!-- intent-bridge-report-start: ${token} -->`;
export const claimMarker = (token: string, sha256?: string) =>
  `<!-- intent-bridge-claim: ${token}${sha256 ? ` sha256:${sha256}` : ""} -->`;
export function hasReportMarker(content: string, token: string, sha256?: string) {
  return (`\n${content.replace(/\r\n/g, "\n")}\n`).includes(`\n${claimMarker(token, sha256)}\n`);
}

const markerPattern = /<!--\s*intent-bridge-(?:claim|report-start):[^\r\n]*?(?:-->|(?=\r?$))/gim;

const hasClaimMarker = (text: string) => text.search(markerPattern) !== -1;
export const redactClaimMarkers = (text: string) => text.replace(markerPattern, "<!-- claimed report -->");

function framedReport(content: string, token: string, footerIndex: number) {
  const opening = "\n" + reportStart(token) + "\n";
  const begin = content.lastIndexOf(opening, footerIndex);
  // A closing marker alone cannot prove which earlier heading began a report.
  if (begin === -1 || content.indexOf(opening) !== begin) return null;
  const heading = /\n\n## Gemini Handoff Report \(([^\r\n]+)\)\n$/.exec(content.slice(0, begin));
  if (!heading || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(heading[1]!)) return null;
  const payload = content.slice(begin + opening.length, footerIndex);
  if (!payload || hasClaimMarker(payload)) return null;
  return { headingIndex: heading.index, payload };
}

export function claimReportEvidence(content: string, token: string) {
  const normalized = `\n${content.replace(/\r\n/g, "\n")}\n`;
  const prefix = `\n<!-- intent-bridge-claim: ${token}`;
  const unhashed = normalized.indexOf(prefix + " -->\n");
  const hashed = normalized.indexOf(prefix + " sha256:");
  if (unhashed < 0 && hashed < 0) return null;
  if (unhashed >= 0 && hashed >= 0) return { state: "unverifiable" as const };
  const index = hashed >= 0 ? hashed : unhashed;
  const frame = framedReport(normalized, token, index);
  if (frame) {
    const sha256 = reportHash(canonicalReport(frame.payload, Infinity));
    if (hashed < 0 || normalized.startsWith(`\n${claimMarker(token, sha256)}\n`, index))
      return { state: "confirmed" as const, sha256 };
  }
  return hashed < 0 ? { state: "legacy_unhashed_present" as const } : { state: "unverifiable" as const };
}

// Offline owner-side evidence only. Never infer consumption from queueMessage.
export function verifyDelivery(input: unknown) {
  const identity = z.object({ workspaceId: z.string().min(1), noteId: scopedId });
  const owned = identity.extend({ ownerAgentId: z.string().regex(AGENT_ID_RE) });
  const { expected, claim, settlement, note, wake } = z.object({
    expected: owned,
    claim: z.object({ claimed: z.boolean(), claimToken: z.string().uuid(), handoff: owned }).optional(),
    settlement: identity.extend({
      ok: z.boolean(), status: z.string(), concurrentIntentEditWarning: z.unknown(),
      report: identity.extend({ ok: z.boolean(), legacyUnverified: z.boolean().optional() }),
    }).optional(),
    note: identity.extend({ content: z.string(), full: z.boolean(), status: z.string() }).optional(),
    wake: owned.extend({ received: z.boolean(), source: z.string() }).optional(),
  }).parse(input);
  validateNoteId(expected.noteId);
  const same = (row: z.infer<typeof identity>) =>
    row.workspaceId === expected.workspaceId && row.noteId === expected.noteId;
  const matches = (row: z.infer<typeof owned>) => same(row) && row.ownerAgentId === expected.ownerAgentId;
  const claimed = !!claim && claim.claimed && matches(claim.handoff);
  const settled = !!settlement && same(settlement) && settlement.ok && settlement.status === "complete" &&
    settlement.concurrentIntentEditWarning === undefined && same(settlement.report) &&
    settlement.report.ok && !settlement.report.legacyUnverified;
  const wakeReceived = !!wake && matches(wake) && wake.received && wake.source === "intent-bridge";
  let reportVerified = false;
  if (claimed && claim && note?.full && same(note) && note.status === "complete" &&
      parseHandoffContent(note.content).frontmatter.ownerAgentId === expected.ownerAgentId) {
    const evidence = claimReportEvidence(note.content, claim.claimToken);
    reportVerified = evidence?.state === "confirmed" &&
      hasReportMarker(note.content, claim.claimToken, evidence.sha256) &&
      note.content.split("<!-- intent-bridge-claim: " + claim.claimToken).length === 2;
  }
  return { claimed, settled, reportVerified, wakeReceived,
    verified: claimed && settled && reportVerified && wakeReceived };
}

export function peelClaimReport(content: string): string | null {
  const footer = /\n<!-- intent-bridge-claim: ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?: sha256:([0-9a-f]{64}))? -->\n*$/.exec(content);
  if (!footer) return null;
  const frame = framedReport(content, footer[1]!, footer.index);
  if (!frame || (footer[2] && reportHash(frame.payload) !== footer[2])) return null;
  return content.slice(0, frame.headingIndex);
}

/** Cap arbitrary text output cleanly to `maxChars`. */
export function truncateText(
  text: string,
  maxChars: number,
): TruncatedTextResult {
  const originalChars = text.length;
  if (originalChars <= maxChars) {
    return { text, truncated: false, originalChars };
  }
  const marker = `\n\n...[truncated; showing ${maxChars} limit of ${originalChars} chars]`;
  const sliceLen = Math.max(0, maxChars - marker.length);
  return {
    text: `${text.slice(0, sliceLen)}${marker}`.slice(0, maxChars),
    truncated: true,
    originalChars,
  };
}
