import { MAX_MCP_RESULT_CHARS, type BridgeConfig } from "./config.js";
import { randomUUID } from "node:crypto";
import { isAbsolute, relative } from "node:path";
import { LeaseFile, LockBusy, unresolved, unresolvedMutation, type ActiveLease, type ConfirmedLease, type FinishWarning, type Lease } from "./leases.js";
import {
  CLOSED_TASK_STATUSES,
  HANDOFF_STATUSES,
  HANDOFF_TAG,
  type HandoffStatus,
  hasReportMarker,
  claimReportEvidence,
  prepareReportAppend,
  peelClaimReport,
  redactClaimMarkers,
  mergeAcceptanceCriteria,
  parseHandoffContent,
  parseApprovedNotes,
  noteAccessSchema,
  noteBatchSchema,
  escapedUnits,
  mcpTextResult,
  MAX_BATCH_TOTAL_CHARS,
  MAX_READ_FETCH_BYTES,
  type NoteBatchInput,
  noteAppendSchema,
  isNoteAppendMarkdown,
  type NoteAccessInput,
  resolveOwnerAgent,
  resolveWorkspaceFolder,
  validateNoteId,
} from "./handoff.js";
import { IntentdArgumentSizeError, IntentdPreSpawnError, IntentdRpcError, type IntentdClient } from "./rpc.js";

interface WorkspaceRecord {
  id: string;
  title?: string;
  status?: string;
  archived?: boolean;
  worktreePath?: string | null;
  repositoryPath?: string | null;
}

interface TaskMetadataRecord {
  status?: string;
  assignedAgentIds?: unknown;
  acceptanceCriteria?: unknown;
}

interface NoteRecord {
  rev?: number;
  id: string;
  workspaceId?: string;
  title?: string;
  tags?: unknown;
  isArchived?: boolean;
  metadata?: {
    task?: TaskMetadataRecord;
  };
  content?: string;
  contentTruncated?: boolean;
  updatedAt?: string;
}

interface AgentRecord {
  id: string;
  workspaceId?: string;
  name?: string | null;
  status?: string;
  retiredAt?: string | null;
}

export interface HandoffSummary {
  rev: number | null;
  leaseState: LeaseState;
  noteId: string;
  workspaceId: string;
  workspaceTitle: string;
  workspaceFolder: string | null;
  title: string;
  status: string;
  updatedAt: string | null;
}

export interface ListHandoffsResult {
  handoffs: HandoffSummary[];
  total: number;
  truncated: boolean;
}

export interface ReadHandoffResult {
  noteId: string;
  workspaceId: string;
  workspaceTitle: string;
  title: string;
  status: string;
  targetFolder: string | null;
  workspaceFolder: string | null;
  ownerAgentId: string | null;
  ownerAgentSource: "frontmatter" | "task_metadata" | "none";
  ownerAgent:
    | {
        id: string;
        name: string | null;
        status: string;
        retired: boolean;
        found: true;
      }
    | {
        id: string;
        found: false;
      }
    | null;
  acceptanceCriteria: string[];
  content: string;
  contentTruncated: boolean;
  updatedAt: string | null;
}

export interface PostReportResult {
  alreadyPosted?: true;
  legacyUnverified?: true;
  ok: true;
  noteId: string;
  workspaceId: string;
  appendedChars: number;
  timestamp: string;
}

export interface SetStatusResult {
  ok: true;
  noteId: string;
  workspaceId: string;
  status: HandoffStatus;
  promotedToTask: boolean;
  concurrentIntentEditWarning?: FinishWarning;
}

export interface NotifyAgentResult {
  alreadyNotified?: true;
  ok: true;
  noteId: string;
  workspaceId: string;
  agentId: string;
  agentName: string | null;
  queuedMessageId: string | null;
  turnId: string | null;
  position: number | null;
}

type FinishStatus = Exclude<HandoffStatus, "in_progress">;
type NotificationOutcome =
  | { status: "not_requested" | "owner_retired" | "uncertain" }
  | { status: "not_sent"; reason: string }
  | { status: "notified"; receipt: NotifyAgentResult };
type SettleResult = SetStatusResult & { report: PostReportResult; notification: NotificationOutcome };

interface ResolvedHandoffNote {
  workspace: WorkspaceRecord;
  workspaceFolder: string | null;
  note: NoteRecord;
}

const VALID_STATUS_SET: ReadonlySet<string> = new Set(HANDOFF_STATUSES);

function hasHandoffTag(tags: unknown): boolean {
  return Array.isArray(tags) && tags.some((tag) => tag === HANDOFF_TAG);
}

function isWorkspaceActive(ws: WorkspaceRecord): boolean {
  if (ws.archived === true) {
    return false;
  }
  return ws.status !== "Archived" && ws.status !== "Retired";
}

function getEffectiveStatus(note: NoteRecord): string {
  const metaStatus = note.metadata?.task?.status;
  if (typeof metaStatus === "string" && metaStatus.trim().length > 0) {
    return metaStatus.trim();
  }
  return "open";
}

type LeaseState = "unclaimed" | "active" | "stale" | "uncertain";
type Filter = "claimable" | "in_progress" | "open" | "all";
type Scope = { workspaceId?: string; workspaceFolder?: string };
type ListInput = Scope & { filter?: Filter; includeCompleted?: boolean };
type WriteInput = { noteId: string; claimToken?: string };
type ClaimBinding = Pick<ReadHandoffResult, "noteId" | "workspaceId" | "status" | "targetFolder" | "ownerAgentId">;
type ClaimOptions = { noteId: string; takeoverStale?: boolean; includeApprovedReadNotes?: boolean; includeBody?: boolean };
type NoteBatchRow = { noteId: string; content: string; truncated: boolean };

// Reserve metadata up front: false is one unit longer than true.
function readBudget(envelope: NoteBatchRow | { notes: NoteBatchRow[] }, output: number, raw = MAX_BATCH_TOTAL_CHARS) {
  const text = JSON.stringify(envelope);
  const serialized = output - text.length;
  const wrapped = MAX_MCP_RESULT_CHARS - JSON.stringify(mcpTextResult(text)).length;
  if (serialized < 0 || wrapped < 0) throw new ScopedNoteError("RPC_ERROR");
  return { raw, serialized, wrapped };
}

const BUNDLE_ERROR = "The approved note bundle could not be read.";
type ClaimResult<H = ReadHandoffResult | ClaimBinding> =
  | { claimed: false; reason: string }
  | {
      claimed: true;
      claimToken: string;
      leaseExpiresAt: string;
      handoff: H;
      notes?: NoteBatchRow[];
      bundleError?: typeof BUNDLE_ERROR;
    };
const pending = (status: string) =>
  status === "open" || status === "not_started";
const isHeldOrClosed = (status: string) => status === "blocked" || CLOSED_TASK_STATUSES.has(status);
const validRev = (rev: number | undefined): rev is number =>
  rev !== undefined && Number.isSafeInteger(rev) && rev >= 0;
const settledStatus = (lease: ConfirmedLease) =>
  lease.phase === "settled_complete" ? "complete"
    : lease.phase === "settled_blocked" ? "blocked" : undefined;

const reportUncertain = () =>
  Error("report_outcome_uncertain: do not re-append; inspect Intent and reconcile before retrying.");
const finishUncertain = () =>
  Error("status_outcome_uncertain: inspect Intent and reconcile before retrying the finish.");
const legacyNotifyUnproven = () =>
  Error("legacy_v1_terminal_notify_unproven: inspect the note and reconcile with all callers stopped.");
const uncertainNotification = () => new NotificationUncertain(
  "Notification outcome uncertain; inspect the owner's queue before taking manual action.",
);
const supersessionFloorRev = (lease: ConfirmedLease) => {
  if (lease.phase === "paused_prerequisite") return Math.max(lease.claimedRev, lease.pausedRev);
  if ("settledRev" in lease) return Math.max(lease.claimedRev, lease.settledRev ?? 0,
    lease.concurrentIntentEditWarning?.expectedRev ?? 0, lease.concurrentIntentEditWarning?.observedRev ?? 0);
  return lease.claimedRev;
};
const explicitlyReopened = (note: NoteRecord, lease: ConfirmedLease) =>
  pending(getEffectiveStatus(note)) && validRev(note.rev) && note.rev > supersessionFloorRev(lease);
const atSettlementGeneration = (note: NoteRecord, lease: ConfirmedLease) =>
  "settledRev" in lease && lease.settledRev !== null && validRev(note.rev) &&
  note.rev === lease.settledRev && getEffectiveStatus(note) === settledStatus(lease);
const fullBody = (note: NoteRecord) =>
  !note.contentTruncated && typeof note.content === "string" ? note.content : undefined;
const observedReport = (note: NoteRecord, token: string) => {
  const content = fullBody(note);
  return content === undefined ? null : claimReportEvidence(content, token);
};
const assertStatus = (status: HandoffStatus) => {
  if (!VALID_STATUS_SET.has(status))
    throw Error(`Invalid status '${String(status)}': expected one of ${HANDOFF_STATUSES.join(", ")}.`);
};
const definiteRefusal = (err: unknown, noteId?: string) =>
  err instanceof IntentdPreSpawnError ||
  err instanceof IntentdRpcError && (err.code === -32601 ||
    (err.code === -32602 && (err.data as { code?: unknown } | undefined)?.code === "not-found") ||
    (noteId !== undefined && err.code === -32603 && err.data === `Note not found: ${noteId}`));

function leaseState(note: NoteRecord, lease: Lease | null, now: number): LeaseState {
  if (!lease) return "unclaimed";
  if (unresolvedMutation(lease) !== null) return "uncertain";
  const status = getEffectiveStatus(note);
  if (!("claimToken" in lease)) return "uncertain";
  if (explicitlyReopened(note, lease) || isHeldOrClosed(status)) return "unclaimed";
  return now < Date.parse(lease.leaseExpiresAt) ? "active" : "stale";
}

class DefiniteStatusRefusal extends Error {}
class HandoffLookupError extends Error {}
const noteErrors = {
  BAD_INPUT: "Invalid scoped note request.",
  DENIED: "The active claim does not authorize this note operation.",
  RPC_ERROR: "The scoped note operation could not be completed.",
  INPUT_TOO_LARGE: "The OS rejected the argument size (E2BIG). No append was submitted.",
  APPEND_UNCERTAIN: "The append may have landed. Inspect the target in Intent; do not retry automatically.",
} as const;
export class ScopedNoteError extends Error {
  constructor(code: keyof typeof noteErrors, policyCode?: string) {
    super(`${code}: ${policyCode ? policyCode + ": " : ""}${noteErrors[code]}`);
  }
}
function checkScopedPolicy(assertPolicyCurrent: () => void) {
  try {
    assertPolicyCurrent();
  } catch (err) {
    const code = err instanceof Error
      ? /^(CONFIG_RESTART_REQUIRED|CONFIG_INVALID_OR_MISSING|CONFIG_LEGACY_ENV_FORBIDDEN):/.exec(err.message)?.[1]
      : undefined;
    throw new ScopedNoteError("DENIED", code);
  }
}

class OwnerRetired extends Error {}
class NotificationUncertain extends Error {}
class ClaimRevisionConflict extends Error {
  constructor(readonly expectedRev: number, readonly observedRev: number | null) {
    super(`concurrent_intent_edit_detected: expectedRev=${expectedRev} observedRev=${observedRev ?? "unclassifiable"}; inspect the note in Intent and reconcile before retrying.`);
  }
}
function matchesFolder(parent: string | undefined, folder: string | null) {
  if (!parent) return true;
  if (!isAbsolute(parent)) throw Error("workspaceFolder must be absolute");
  if (!folder || !isAbsolute(folder)) return false;
  const rel = relative(parent, folder);
  return rel !== ".." && !rel.startsWith("../") && !isAbsolute(rel);
}
async function mapConcurrent<T, R>(
  items: readonly T[],
  concurrency: number,
  worker: (item: T) => Promise<R>,
): Promise<R[]> {
  const results = new Array<R>(items.length);
  let cursor = 0;
  const runners = Array.from({ length: Math.min(concurrency, items.length) }, async () => {
    while (cursor < items.length) {
      const index = cursor++;
      results[index] = await worker(items[index]!);
    }
  });
  await Promise.all(runners);
  return results;
}

function jsonEscapeWidths(point: string): { encoded: number; wrapped: number } {
  const cp = point.codePointAt(0)!;
  if (cp === 0x22 || cp === 0x5c) return { encoded: 2, wrapped: 4 };
  if (cp === 0x08 || cp === 0x09 || cp === 0x0a || cp === 0x0c || cp === 0x0d) {
    return { encoded: 2, wrapped: 3 };
  }
  if (cp < 0x20 || (cp >= 0xd800 && cp <= 0xdfff)) return { encoded: 6, wrapped: 7 };
  return { encoded: point.length, wrapped: point.length };
}

export class HandoffBridgeService {
  readonly config: BridgeConfig;
  private readonly client: IntentdClient;
  private readonly nowFn: () => Date;
  private readonly noteWorkspaceCache = new Map<string, string>();

  constructor(
    client: IntentdClient,
    config: BridgeConfig,
    nowFn: () => Date = () => new Date(),
  ) {
    this.client = client;
    this.config = config;
    this.nowFn = nowFn;
  }

  private async discover(input?: ListInput): Promise<HandoffSummary[]> {
    const filter =
      input?.filter ??
      (input?.includeCompleted === undefined
        ? "claimable"
        : input.includeCompleted
          ? "all"
          : "open");
    const filterWorkspaceId = input?.workspaceId?.trim();
    const workspaces = await this.listAllowedWorkspaces(
      filterWorkspaceId && filterWorkspaceId.length > 0
        ? filterWorkspaceId
        : undefined,
    );

    const discovered: HandoffSummary[] = [];

    for (const ws of workspaces) {
      const workspaceFolder = resolveWorkspaceFolder(ws);
      if (!matchesFolder(input?.workspaceFolder, workspaceFolder)) continue;
      const notes = await this.listWorkspaceNotesSlim(ws.id);
      const workspaceTitle = ws.title?.trim() || ws.id;

      for (const note of notes) {
        if (
          note.id.toLowerCase() === "spec" ||
          note.isArchived === true ||
          !hasHandoffTag(note.tags)
        ) {
          continue;
        }

        const status = getEffectiveStatus(note);

        if (
          (filter === "open" && CLOSED_TASK_STATUSES.has(status)) ||
          (filter === "in_progress" && status !== "in_progress") ||
          (filter === "claimable" && !pending(status))
        )
          continue;
        const lease = await new LeaseFile(
          this.config.leaseDir,
          ws.id,
          note.id,
        ).read();
        const state = leaseState(note, lease, this.nowFn().getTime());
        if (filter === "claimable" && state !== "unclaimed") continue;

        discovered.push({
          rev: note.rev ?? null,
          leaseState: state,
          noteId: note.id,
          workspaceId: ws.id,
          workspaceTitle,
          workspaceFolder,
          title: note.title?.trim() || "(untitled)",
          status,
          updatedAt: note.updatedAt ?? null,
        });
      }
    }

    const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
    return discovered.sort(
      (a, b) =>
        (Date.parse(a.updatedAt ?? "") || 0) -
          (Date.parse(b.updatedAt ?? "") || 0) ||
        compare(a.noteId, b.noteId) ||
        compare(a.workspaceId, b.workspaceId),
    );
  }

  async listHandoffs(input?: ListInput): Promise<ListHandoffsResult> {
    const discovered = await this.discover(input);
    const capped: HandoffSummary[] = [];
    let truncated = false;
    let runningBytes = 64; // reserve space for total and truncation metadata

    for (const entry of discovered) {
      const entryLen =
        JSON.stringify(entry).length + (capped.length > 0 ? 1 : 0);
      if (runningBytes + entryLen > this.config.maxOutputChars) {
        truncated = true;
        break;
      }
      capped.push(entry);
      runningBytes += entryLen;
    }

    return {
      handoffs: capped,
      total: discovered.length,
      truncated,
    };
  }

  async readHandoff(input: { noteId: string }): Promise<ReadHandoffResult> {
    return this.describe(await this.resolveHandoffNote(input.noteId));
  }

  private async fillApprovedRow(workspaceId: string, row: NoteBatchRow, budget: ReturnType<typeof readBudget>) {
    const note = await this.getApprovedTarget(workspaceId, row.noteId, MAX_READ_FETCH_BYTES);
    if (typeof note.content !== "string") throw new ScopedNoteError("RPC_ERROR");
    const content = redactClaimMarkers(note.content);
    const innerEscaped = JSON.stringify(content).slice(1, -1);
    const fullSerialized = innerEscaped.length;
    const fullWrapped = escapedUnits(innerEscaped);
    if (content.length <= budget.raw && fullSerialized <= budget.serialized && fullWrapped <= budget.wrapped) {
      budget.raw -= content.length;
      budget.serialized -= fullSerialized;
      budget.wrapped -= fullWrapped;
      row.content = content;
      row.truncated = note.contentTruncated === true;
      return;
    }
    let chars = 0;
    for (const point of content) {
      const { encoded, wrapped } = jsonEscapeWidths(point);
      if (point.length > budget.raw || encoded > budget.serialized || wrapped > budget.wrapped) break;
      budget.raw -= point.length;
      budget.serialized -= encoded;
      budget.wrapped -= wrapped;
      chars += point.length;
    }
    row.content = content.slice(0, chars);
    row.truncated = note.contentTruncated === true || chars < content.length;
  }

  async readNote(input: NoteAccessInput, assertPolicyCurrent: () => void) {
    if (!noteAccessSchema.safeParse(input).success) throw new ScopedNoteError("BAD_INPUT");
    return this.withApprovedNote(input, "read", assertPolicyCurrent, async (workspaceId) => {
      const row = { noteId: input.noteId, content: "", truncated: false };
      await this.fillApprovedRow(workspaceId, row, readBudget(row, this.config.maxBatchOutputChars));
      return row;
    });
  }

  async readNotes(input: NoteBatchInput, assertPolicyCurrent: () => void) {
    if (!noteBatchSchema.safeParse(input).success) throw new ScopedNoteError("BAD_INPUT");
    if (input.handoffId.toLowerCase() === "spec") throw new ScopedNoteError("DENIED");
    checkScopedPolicy(assertPolicyCurrent);
    try {
      return await this.withNote(input.handoffId, ({ workspace }, _file, lease) =>
        this.readNotesLocked(workspace, lease, input, assertPolicyCurrent, this.config.maxBatchOutputChars));
    } catch (err) {
      if (err instanceof ScopedNoteError) throw err;
      throw new ScopedNoteError(err instanceof LockBusy || err instanceof HandoffLookupError ? "DENIED" : "RPC_ERROR");
    }
  }

  private async readNotesLocked(
    workspace: WorkspaceRecord, lease: Lease | null, input: NoteBatchInput,
    assertPolicyCurrent: () => void, maxOutputChars: number,
  ): Promise<{ notes: NoteBatchRow[] }> {
    if (workspace.status !== "Active" || !isWorkspaceActive(workspace) ||
        (this.config.workspaceAllowlist && !this.config.workspaceAllowlist.has(workspace.id))) {
      throw new ScopedNoteError("DENIED");
    }
    const assertLease = () => {
      checkScopedPolicy(assertPolicyCurrent);
      if (lease?.phase !== "active" || lease.claimToken !== input.claimToken ||
          unresolvedMutation(lease) || this.nowFn().getTime() >= Date.parse(lease.leaseExpiresAt))
        throw new ScopedNoteError("DENIED");
    };
    const liveGrants = async () => {
      assertLease();
      const live = await this.tryGetActiveHandoffNote(workspace, input.handoffId);
      assertLease();
      if (!live || live.note.workspaceId !== workspace.id || live.note.isArchived !== false ||
          getEffectiveStatus(live.note) !== "in_progress") throw new ScopedNoteError("DENIED");
      const content = fullBody(live.note);
      const grants = content === undefined ? undefined : parseApprovedNotes(content)?.read;
      if (!grants) throw new ScopedNoteError("DENIED");
      return grants;
    };

    const grants = await liveGrants();
    const ids = input.noteIds ?? [...grants];
    if (ids.some((id) => !grants.has(id))) throw new ScopedNoteError("DENIED");
    const notes = ids.map((noteId) => ({ noteId, content: "", truncated: false }));
    const budget = readBudget({ notes }, maxOutputChars, input.totalMaxChars);
    for (const row of notes) {
      assertLease();
      await this.fillApprovedRow(workspace.id, row, budget);
    }

    const finalGrants = await liveGrants();
    if (ids.some((id) => !finalGrants.has(id))) throw new ScopedNoteError("DENIED");
    assertLease();
    return { notes };
  }

  async appendNote(input: NoteAccessInput & { markdown: string }, assertPolicyCurrent: () => void) {
    if (!noteAppendSchema(this.config.maxReportChars).safeParse(input).success ||
        !isNoteAppendMarkdown(input.markdown)) throw new ScopedNoteError("BAD_INPUT");
    if (input.noteId.toLowerCase() === "spec") throw new ScopedNoteError("DENIED");
    let mayHaveAppended = false;
    try {
      return await this.withApprovedNote(input, "append", assertPolicyCurrent, async (workspaceId, recheck) => {
        const target = await this.getApprovedTarget(workspaceId, input.noteId);
        if (!Array.isArray(target.tags) || target.tags.some((tag: unknown) =>
          typeof tag !== "string" || tag.toLowerCase() === HANDOFF_TAG)) {
          throw new ScopedNoteError("DENIED");
        }
        recheck();
        mayHaveAppended = true;
        try {
          const reply = await this.client.call<{ ok: boolean; noteId: string }>("note.add", {
            workspaceId, noteId: input.noteId, content: input.markdown, position: "end",
          });
          if (reply?.ok !== true || reply.noteId !== input.noteId)
            throw new ScopedNoteError("APPEND_UNCERTAIN");
        } catch (err) {
          if (definiteRefusal(err, input.noteId)) {
            mayHaveAppended = false;
            if (err instanceof IntentdArgumentSizeError) throw new ScopedNoteError("INPUT_TOO_LARGE");
            throw new ScopedNoteError("RPC_ERROR");
          }
          throw err;
        }
        return { noteId: input.noteId, appended: true as const };
      });
    } catch (err) {
      // Even lock cleanup can fail after the daemon has accepted the append.
      if (mayHaveAppended) throw new ScopedNoteError("APPEND_UNCERTAIN");
      throw err;
    }
  }

  private async withApprovedNote<T>(
    input: NoteAccessInput, operation: "read" | "append", assertPolicyCurrent: () => void,
    action: (workspaceId: string, recheck: () => void) => Promise<T>,
  ) {
    if (input.handoffId.toLowerCase() === "spec") throw new ScopedNoteError("DENIED");
    checkScopedPolicy(assertPolicyCurrent);
    try {
      const workspace = await this.resolveWorkspaceForNote(input.handoffId);
      const file = new LeaseFile(this.config.leaseDir, workspace.id, input.handoffId);
      return await file.locked(async () => {
        checkScopedPolicy(assertPolicyCurrent);
        if (workspace.status !== "Active" || !isWorkspaceActive(workspace)) {
          throw new ScopedNoteError("DENIED");
        }
        const lease = await file.read();
        const recheck = () => {
          checkScopedPolicy(assertPolicyCurrent);
          if (lease?.phase !== "active" || lease.claimToken !== input.claimToken ||
              unresolvedMutation(lease) || this.nowFn().getTime() >= Date.parse(lease.leaseExpiresAt))
            throw new ScopedNoteError("DENIED");
        };
        const live = await this.tryGetActiveHandoffNote(workspace, input.handoffId);
        recheck();
        if (!live || live.note.workspaceId !== workspace.id || live.note.isArchived !== false ||
            getEffectiveStatus(live.note) !== "in_progress") throw new ScopedNoteError("DENIED");
        const body = fullBody(live.note);
        if (body === undefined || !parseApprovedNotes(body)?.[operation].has(input.noteId))
          throw new ScopedNoteError("DENIED");
        const result = await action(workspace.id, recheck);
        if (operation === "read") recheck();
        return result;
      });
    } catch (err) {
      if (err instanceof ScopedNoteError) throw err;
      throw new ScopedNoteError(err instanceof LockBusy || err instanceof HandoffLookupError ? "DENIED" : "RPC_ERROR");
    }
  }

  private async getApprovedTarget(workspaceId: string, noteId: string, maxContentBytes = this.config.maxNoteBytes): Promise<NoteRecord> {
    let res: { note?: NoteRecord };
    try {
      res = await this.client.call("note.get", { workspaceId, noteId, maxContentBytes });
    } catch (err) {
      if (err instanceof IntentdRpcError && err.code !== -32601 && definiteRefusal(err, noteId))
        throw new ScopedNoteError("DENIED");
      throw err;
    }
    const note = res?.note;
    if (note?.id !== noteId || note.workspaceId !== workspaceId || note.isArchived !== false)
      throw new ScopedNoteError("DENIED");
    return note;
  }

  private async describe({
    workspace,
    workspaceFolder,
    note,
  }: ResolvedHandoffNote, maxChars = this.config.maxOutputChars): Promise<ReadHandoffResult> {
    if (note.contentTruncated || typeof note.content !== "string")
      throw Error("The task body may be truncated; shorten the handoff in Intent.");
    const parsed = parseHandoffContent(redactClaimMarkers(note.content));
    const { ownerAgentId, source: ownerAgentSource } = resolveOwnerAgent(
      parsed.frontmatter.ownerAgentId,
      note.metadata?.task?.assignedAgentIds,
    );

    let ownerAgent: ReadHandoffResult["ownerAgent"] = null;
    if (ownerAgentId) {
      try {
        const res = await this.client.call<{ agent: AgentRecord }>(
          "agent.get",
          {
            agentId: ownerAgentId,
            workspaceId: workspace.id,
          },
        );
        if (res.agent && res.agent.workspaceId === workspace.id) {
          ownerAgent = {
            id: res.agent.id,
            name: res.agent.name ?? null,
            status: res.agent.status ?? "unknown",
            retired: Boolean(res.agent.retiredAt),
            found: true,
          };
        } else {
          ownerAgent = { id: ownerAgentId, found: false };
        }
      } catch {
        ownerAgent = { id: ownerAgentId, found: false };
      }
    }

    const status = getEffectiveStatus(note);
    const targetFolder = parsed.frontmatter.workspaceFolder ?? workspaceFolder;

    const envelopeBase: Omit<
      ReadHandoffResult,
      "content" | "contentTruncated" | "acceptanceCriteria"
    > = {
      noteId: note.id,
      workspaceId: workspace.id,
      workspaceTitle: redactClaimMarkers(workspace.title?.trim() || workspace.id),
      title: redactClaimMarkers(note.title?.trim() || "(untitled)"),
      status,
      targetFolder,
      workspaceFolder,
      ownerAgentId,
      ownerAgentSource,
      ownerAgent,
      updatedAt: note.updatedAt ?? null,
    };
    let body = note.content;
    let content = redactClaimMarkers(body);
    let criteria = parsed.acceptanceCriteria;
    for (;;) {
      const result = {
        ...envelopeBase,
        acceptanceCriteria: mergeAcceptanceCriteria(
          note.metadata?.task?.acceptanceCriteria,
          criteria,
        ).map(redactClaimMarkers),
        content,
        contentTruncated: body !== note.content,
      };
      if (JSON.stringify(result).length <= maxChars) return result;
      const prefix = peelClaimReport(body);
      if (prefix === null)
        throw Error("Shorten the handoff in Intent; the full task must fit in one result.");
      body = prefix;
      content = redactClaimMarkers(body);
      criteria = parseHandoffContent(content).acceptanceCriteria;
    }
  }

  private async withNote<T>(
    noteId: string,
    action: (
      ctx: ResolvedHandoffNote,
      file: LeaseFile,
      lease: Lease | null,
    ) => Promise<T>,
  ) {
    noteId = validateNoteId(noteId);
    const workspace = await this.resolveWorkspaceForNote(noteId);
    const file = new LeaseFile(this.config.leaseDir, workspace.id, noteId);
    return file.locked(async () => {
      const live = await this.tryGetActiveHandoffNote(workspace, noteId);
      if (!live) throw Error("Handoff no longer eligible");
      return action(live, file, await file.read());
    });
  }

  async claimNextHandoff(
    input: Scope & { takeoverStale?: boolean },
  ): Promise<ClaimResult> {
    const candidates = await this.discover({
      ...input,
      filter: input.takeoverStale ? "open" : "claimable",
    });
    for (const c of candidates) {
      if (
        !pending(c.status) &&
        !(c.status === "in_progress" && c.leaseState === "stale")
      )
        continue;
      const claim = await this.claimScoped(c.noteId, input.takeoverStale, {
        ...input,
        workspaceId: c.workspaceId,
      });
      if (claim.claimed) return claim;
    }
    return { claimed: false, reason: "no_available_handoff" };
  }
  claimHandoff(input: ClaimOptions & { includeBody?: true }, assertPolicyCurrent?: () => void):
    Promise<ClaimResult<ReadHandoffResult>>;
  claimHandoff(input: ClaimOptions, assertPolicyCurrent?: () => void): Promise<ClaimResult>;
  claimHandoff(input: ClaimOptions, assertPolicyCurrent: () => void = () => {}) {
    return this.claimScoped(input.noteId, input.takeoverStale, {}, input, assertPolicyCurrent);
  }
  private async claimScoped(
    noteId: string,
    takeover: boolean | undefined,
    scope: Scope,
    options: Pick<ClaimOptions, "includeBody" | "includeApprovedReadNotes"> = {},
    assertPolicyCurrent: () => void = () => {},
  ): Promise<ClaimResult> {
    try {
      return await this.withNote<ClaimResult>(
        noteId,
        async (ctx, file, current) => {
          const { note, workspace } = ctx;
          if (
            (scope.workspaceId && workspace.id !== scope.workspaceId) ||
            !matchesFolder(scope.workspaceFolder, ctx.workspaceFolder)
          )
            return { claimed: false, reason: "workspace_changed" };
          const status = getEffectiveStatus(note);
          const now = this.nowFn();
          const reason = unresolvedMutation(current);
          if (reason !== null) return { claimed: false, reason };
          const old = current && "claimToken" in current ? current : null;
          const state = leaseState(note, old, now.getTime());
          if (isHeldOrClosed(status) || !(
            (pending(status) && (!old || state === "unclaimed")) ||
            (takeover && status === "in_progress" && state === "stale" &&
              (old?.phase === "active" || old?.phase === "paused_prerequisite"))
          ))
            return {
              claimed: false,
              reason: state === "active" ? "already_claimed" : "not_claimable",
            };

          const checkedRev = note.rev;
          if (!validRev(checkedRev) || !Number.isSafeInteger(checkedRev + 1))
            throw Error("Intent note revision unavailable");
          const lease = this.newAttempt(ctx, now, checkedRev, old);
          const envelope = {
            claimed: true as const,
            claimToken: lease.claimToken,
            leaseExpiresAt: lease.leaseExpiresAt,
          };
          const budget = this.config.maxOutputChars -
            JSON.stringify({ ...envelope, handoff: {} }).length + 2 -
            Math.max(0, "in_progress".length - status.length);
          const bundle = options.includeApprovedReadNotes === true;
          const bundleReserve = bundle ? JSON.stringify({ bundleError: BUNDLE_ERROR }).length - 1 : 0;
          let handoff: ReadHandoffResult | ClaimBinding;
          if (options.includeBody === false) {
            const content = fullBody(note);
            if (content === undefined)
              throw Error("The task body may be truncated; shorten the handoff in Intent.");
            const { frontmatter } = parseHandoffContent(content);
            const { ownerAgentId } = resolveOwnerAgent(frontmatter.ownerAgentId, note.metadata?.task?.assignedAgentIds);
            handoff = {
              noteId: note.id, workspaceId: workspace.id, ownerAgentId,
              targetFolder: frontmatter.workspaceFolder ?? ctx.workspaceFolder, status: "in_progress",
            };
          } else {
            handoff = await this.describe(ctx, budget - bundleReserve);
          }
          const result = { ...envelope, handoff: { ...handoff, status: "in_progress" } };
          if (JSON.stringify(result).length + bundleReserve > this.config.maxOutputChars)
            throw Error("Shorten the handoff in Intent; the full claim receipt must fit in one result.");

          // Called only after the claim is durable, under this same (non-reentrant) lock.
          const completeClaim = async (active: ActiveLease): Promise<ClaimResult> => {
            if (!bundle) return result;
            try {
              const remaining = this.config.maxOutputChars - JSON.stringify(result).length + 1;
              const { notes } = await this.readNotesLocked(workspace, active, {
                handoffId: note.id, claimToken: active.claimToken,
              }, assertPolicyCurrent, remaining);
              return { ...result, notes };
            } catch {
              return { ...result, bundleError: BUNDLE_ERROR };
            }
          };
          if (status === "in_progress") {
            const live = await this.tryGetActiveHandoffNote(workspace, note.id);
            if (!live || getEffectiveStatus(live.note) !== status || live.note.rev !== checkedRev)
              return { claimed: false, reason: "intent_changed" };
            await file.write(lease);
            return completeClaim(lease);
          }
          const reservation = {
            schemaVersion: 2 as const, phase: "reserving" as const,
            workspaceId: workspace.id, noteId: note.id,
            candidate: lease, previous: old, acknowledged: false,
          };
          await file.write(reservation);
          const expectedRev = checkedRev + 1;
          let observedRev: number | null = null;
          try {
            await this.changeStatus(ctx, "in_progress");
            reservation.acknowledged = true;
            await file.write(reservation);
            const live = await this.tryGetActiveHandoffNote(workspace, note.id);
            observedRev = validRev(live?.note.rev) ? live.note.rev : null;
            if (!live || getEffectiveStatus(live.note) !== "in_progress" || observedRev !== expectedRev)
              throw new ClaimRevisionConflict(expectedRev, observedRev);
            await file.write({ ...lease, claimedRev: expectedRev });
          } catch (err) {
            if (err instanceof DefiniteStatusRefusal) {
              if (old) await file.write(old);
              else await file.forget();
              throw err;
            }
            const conflictReason = err instanceof ClaimRevisionConflict
              ? "concurrent_intent_edit_detected" : "claim_outcome_uncertain";
            await file.write({ ...reservation, phase: "uncertain_claim", conflictReason, observedRev });
            if (err instanceof ClaimRevisionConflict) throw err;
            throw Error("claim_outcome_uncertain: inspect Intent and reconcile before retrying.", { cause: err });
          }
          return completeClaim({ ...lease, claimedRev: expectedRev });
        },
      );
    } catch (e) {
      if (e instanceof LockBusy) return { claimed: false, reason: "busy" };
      throw e;
    }
  }
  private newAttempt(
    { note, workspace }: ResolvedHandoffNote, now: Date, claimedRev: number,
    previous: ConfirmedLease | null,
  ): ActiveLease {
    return {
      schemaVersion: 2,
      phase: "active",
      attempt: (previous?.attempt ?? 0) + 1,
      workspaceId: workspace.id, noteId: note.id,
      claimToken: randomUUID(),
      claimedAt: now.toISOString(),
      leaseExpiresAt: new Date(now.getTime() + this.config.leaseTtlMs).toISOString(),
      claimedRev, notification: { status: "ready" }, reportState: { state: "none" },
    };
  }

  private authorize(
    note: NoteRecord,
    current: Lease | null,
    token?: string,
    operation: "write" | "report_replay" | "status_replay" | "manual_status" | "notify" = "write",
  ): ConfirmedLease | null {
    const fence = unresolvedMutation(current);
    if (fence === "claim_outcome_uncertain") throw Error("claim_outcome_uncertain: reconcile before writing.");
    if (fence === "status_outcome_uncertain") throw finishUncertain();
    if (fence === "report_outcome_uncertain" &&
        (operation !== "report_replay" || token === undefined)) throw reportUncertain();
    const lease = current && "claimToken" in current ? current : null;
    const now = this.nowFn().getTime();
    const status = getEffectiveStatus(note);
    const settlementMatches = lease && settledStatus(lease) === status;
    if (operation === "notify" && lease && token === lease.claimToken) {
      if (lease.notification.status === "notified") return lease;
      if (lease.notification.status === "sending") throw uncertainNotification();
      if (lease.legacyV1 && lease.phase === "active" && isHeldOrClosed(status))
        throw legacyNotifyUnproven();
    }
    if (isHeldOrClosed(status) && !(
      (operation === "notify" && status !== "cancelled" && (!lease || settlementMatches)) ||
      ((operation === "report_replay" || operation === "status_replay") &&
        token !== undefined && settlementMatches)
    )) throw Error("Handoff is on hold or closed; reopen it in Intent.");

    if (token !== undefined) {
      if (
        !lease ||
        token !== lease.claimToken ||
        now >= Date.parse(lease.leaseExpiresAt) ||
        !(settlementMatches || (lease.phase === "active" && status === "in_progress"))
      ) throw Error("Invalid, expired, or superseded claim token.");
      if (operation === "notify" && "settledRev" in lease && !atSettlementGeneration(note, lease))
        throw Error("Cannot queue on an unproven or superseded settlement generation.");
      return lease;
    }
    if (lease && operation === "manual_status") {
      if (!explicitlyReopened(note, lease) || lease.notification.status === "sending")
        throw Error("This handoff requires its claim token or a proved reopen in Intent with no uncertain notification.");
      return null;
    }
    if (lease?.phase === "paused_prerequisite" || settlementMatches ||
        (lease && leaseState(note, lease, now) === "active"))
      throw Error("This handoff requires its claim token.");
    return null;
  }

  pauseHandoff(input: { noteId: string; claimToken: string; pauseReason: string }) {
    return this.withNote(input.noteId, async ({ note }, file, lease) => {
      const active = this.authorize(note, lease, input.claimToken);
      if (active?.phase !== "active" || !validRev(note.rev))
        throw Error("Pause requires an active claim and a valid Intent revision.");
      const pauseReason = this.validateReason(input.pauseReason);
      await file.write({
        ...active, phase: "paused_prerequisite", pauseReason,
        pausedRev: note.rev, pausedAt: this.nowFn().toISOString(),
      });
      return { paused: true, noteId: note.id };
    });
  }

  resumeHandoff(input: { noteId: string; previousClaimToken: string; resumeReason: string }) {
    return this.withNote(input.noteId, async (ctx, file, lease) => {
      const { note } = ctx;
      this.validateReason(input.resumeReason);
      const fence = unresolvedMutation(lease);
      if (fence === "claim_outcome_uncertain") throw Error("claim_outcome_uncertain: reconcile before resuming.");
      if (fence === "report_outcome_uncertain") throw reportUncertain();
      if (fence === "status_outcome_uncertain") throw finishUncertain();
      if (getEffectiveStatus(note) !== "in_progress")
        throw Error("Handoff is no longer in progress; check its status in Intent.");
      const now = this.nowFn();
      if (
        lease?.phase !== "paused_prerequisite" ||
        input.previousClaimToken !== lease.claimToken ||
        now.getTime() >= Date.parse(lease.leaseExpiresAt) ||
        note.rev !== lease.pausedRev
      ) throw Error("Cannot resume: pause token expired or superseded, or Intent revision changed.");
      const next = this.newAttempt(ctx, now, lease.pausedRev, lease);
      await file.write(next);
      return {
        resumed: true, noteId: note.id, attempt: next.attempt,
        claimToken: next.claimToken, leaseExpiresAt: next.leaseExpiresAt,
      };
    });
  }

  private validateReason(reason: string) {
    const trimmed = reason.trim();
    if (!trimmed || reason.includes("\0") || reason.length > this.config.maxMessageChars)
      throw Error("Provide a non-empty reason within the message limit.");
    return trimmed;
  }

  async unlockHandoff(rawNoteId: string) {
    const noteId = validateNoteId(rawNoteId);
    const workspace = await this.resolveWorkspaceForNote(noteId);
    await new LeaseFile(this.config.leaseDir, workspace.id, noteId).unlock();
    return { unlocked: true, noteId };
  }

  reconcileHandoff(noteId: string, daemonRestarted: boolean,
    confirmLegacy?: { allowWithoutReport: boolean }) {
    return this.withNote(noteId, async ({ note }, file, lease) => {
      if (confirmLegacy) {
        const fence = unresolvedMutation(lease);
        if (fence === "claim_outcome_uncertain") throw Error("claim_outcome_uncertain: reconcile the claim separately.");
        if (fence === "report_outcome_uncertain") throw reportUncertain();
        if (fence === "status_outcome_uncertain") throw finishUncertain();
        const status = getEffectiveStatus(note);
        if (!lease || lease.phase !== "active" || !lease.legacyV1 || lease.notification.status !== "ready" ||
            (status !== "complete" && status !== "blocked") || !validRev(note.rev))
          throw legacyNotifyUnproven();
        const observed = observedReport(note, lease.claimToken);
        const proof = observed?.state === "unverifiable" ? null : observed;
        if (!proof && !confirmLegacy.allowWithoutReport)
          throw Error("report_required: confirm the legacy report marker or explicitly allowWithoutReport.");
        await file.write({ ...lease, phase: status === "complete" ? "settled_complete" : "settled_blocked",
          settledRev: note.rev, reportState: lease.reportState.state === "confirmed"
            ? lease.reportState : proof ?? lease.reportState });
        return { reconciled: true, outcome: "legacy_settled_confirmed" };
      }
      if (!unresolved(lease)) {
        if (lease?.reportState.state === "appending_uncertain") {
          const { sha256 } = lease.reportState;
          const content = fullBody(note);
          if (content !== undefined && hasReportMarker(content, lease.claimToken, sha256)) {
            await file.write({ ...lease, reportState: { state: "confirmed", sha256 } });
            return { reconciled: true, outcome: "observed_commit" };
          }
          if (!daemonRestarted || content === undefined) throw reportUncertain();
          await file.write({ ...lease, reportState: { state: "none" } });
          return { reconciled: true, outcome: "daemon_restarted" };
        }
        if (lease?.phase === "active" && lease.finishPending) {
          // Status/revision alone does not attribute a terminal state to our RPC instead of a human edit.
          if (!daemonRestarted) throw finishUncertain();
          await file.write({ ...lease, finishPending: undefined });
          return { reconciled: true, outcome: "daemon_restarted" };
        }
        throw Error("No unresolved claim or settlement for this note.");
      }
      const expectedRev = lease.candidate.claimedRev + 1;
      const knownConflict = lease.phase === "uncertain_claim" &&
        lease.conflictReason === "concurrent_intent_edit_detected" &&
        lease.observedRev !== null;
      // An unrelated Intent edit could produce the same status/rev while the RPC is still outstanding.
      const status = getEffectiveStatus(note);
      if (lease.acknowledged && !knownConflict && status === "in_progress" && note.rev === expectedRev) {
        // No token was issued for the interrupted claim. The commit is recorded, not reissued.
        await file.write({ ...lease.candidate, claimedRev: expectedRev });
        return { reconciled: true, outcome: "observed_commit" };
      }
      if (!daemonRestarted)
        throw Error("claim_outcome_uncertain: no positive commit evidence; stop callers and restart intentd before reconciling.");
      if (lease.previous && pending(status) && note.rev === lease.candidate.claimedRev)
        await file.write(lease.previous);
      else await file.forget();
      return { reconciled: true, outcome: "daemon_restarted" };
    });
  }

  postReport(input: WriteInput & { markdown: string }): Promise<PostReportResult> {
    return this.withNote(input.noteId, async (ctx, file, lease) => {
      const held = this.authorize(ctx.note, lease, input.claimToken, "report_replay");
      return (await this.stageReport(ctx, file, held, input.markdown, true)).report;
    });
  }

  private async stageReport(
    { note, workspace }: ResolvedHandoffNote, file: LeaseFile, lease: ConfirmedLease | null,
    markdown: string, legacyReplay: boolean,
  ): Promise<{ report: PostReportResult; lease: ConfirmedLease | null }> {
    const now = this.nowFn();
    const { sha256, formatted } = prepareReportAppend(markdown, this.config.maxReportChars, now, lease?.claimToken);
    const result = { ok: true as const, noteId: note.id, workspaceId: workspace.id, timestamp: now.toISOString() };
    const replay = { ...result, appendedChars: 0, alreadyPosted: true as const };
    if (lease) {
      const content = fullBody(note);
      const state = lease.reportState;
      const confirm = async (hash: string) => {
        const confirmed = { ...lease, reportState: { state: "confirmed" as const, sha256: hash } };
        await file.write(confirmed);
        return confirmed;
      };
      const assertIdentity = (committed: string) => {
        if (committed !== sha256) throw Error("report_identity_mismatch: this claim already has a different report.");
      };
      if (state.state === "confirmed") {
        assertIdentity(state.sha256);
        return { lease, report: replay };
      }
      if (state.state === "appending_uncertain") {
        if (state.sha256 !== sha256 || content === undefined ||
            !hasReportMarker(content, lease.claimToken, sha256)) throw reportUncertain();
        return { lease: await confirm(sha256), report: replay };
      }
      if (content === undefined) throw Error("Cannot verify report marker in a truncated or unavailable note.");
      const observed = observedReport(note, lease.claimToken);
      if (observed?.state === "confirmed") {
        assertIdentity(observed.sha256);
        return { lease: await confirm(observed.sha256), report: replay };
      }
      if (observed?.state === "unverifiable")
        throw Error("report_identity_unverifiable: the saved report frame could not be verified.");
      if (observed?.state === "legacy_unhashed_present" || state.state === "legacy_unhashed_present") {
        if (legacyReplay && lease.phase === "active") {
          const legacy = { ...lease, reportState: { state: "legacy_unhashed_present" as const } };
          if (state.state !== "legacy_unhashed_present") await file.write(legacy);
          return { lease: legacy, report: { ...replay, legacyUnverified: true } };
        }
        throw Error("report_identity_unverifiable: this legacy marker does not identify its Markdown.");
      }
      if (lease.phase !== "active") throw Error("Claim is settled; cannot append a new report.");
    }
    if (lease) await file.write({ ...lease, reportState: { state: "appending_uncertain", sha256 } });
    try {
      const reply = await this.client.call<{ ok: boolean; noteId: string }>("note.add", {
        workspaceId: workspace.id, noteId: note.id, content: formatted, position: "end",
      });
      if (reply?.ok !== true || reply.noteId !== note.id) throw Error("Intent did not confirm the report append.");
    } catch (err) {
      if (!lease) throw err;
      if (definiteRefusal(err, note.id)) {
        await file.write(lease);
        throw err;
      }
      throw reportUncertain();
    }
    const confirmed = lease && { ...lease, reportState: { state: "confirmed" as const, sha256 } };
    if (confirmed) await file.write(confirmed);
    return { lease: confirmed, report: { ...result, appendedChars: formatted.length } };
  }

  setStatus(input: WriteInput & { status: HandoffStatus; allowWithoutReport?: boolean }): Promise<SetStatusResult> {
    return this.withNote(input.noteId, async (ctx, file, lease) => {
      const live = getEffectiveStatus(ctx.note);
      const held = this.authorize(ctx.note, lease, input.claimToken,
        input.claimToken === undefined ? "manual_status" : input.status === live ? "status_replay" : "write");
      if (held) {
        if (input.status === "in_progress") return this.statusResult(ctx, input.status);
        return (await this.finish(ctx, file, held, input.status, input.allowWithoutReport === true)).result;
      }
      assertStatus(input.status);
      if (lease) await file.forget();
      return this.changeStatus(ctx, input.status);
    });
  }

  async settleHandoff(input: {
    noteId: string; claimToken: string; markdown: string; status: FinishStatus; message?: string;
  }): Promise<SettleResult> {
    if (input.status !== "blocked" && input.status !== "complete") throw Error("Finish requires complete or blocked.");
    const message = input.message === undefined ? undefined : this.validateMessage(input.message);
    return this.withNote(input.noteId, async (ctx, file, lease) => {
      const held = this.authorize(ctx.note, lease, input.claimToken, "report_replay");
      if (!held || (held.phase !== "active" && settledStatus(held) !== input.status))
        throw Error("Claim is settled with a different status.");
      const { report, lease: reported } = await this.stageReport(ctx, file, held, input.markdown, false);
      if (!reported) throw Error("Settlement requires a claim.");
      // The append can change the revision (and can overlap a human hold). Do not finish on its pre-append snapshot.
      const fresh = await this.tryGetActiveHandoffNote(ctx.workspace, ctx.note.id);
      if (!fresh) throw Error("Handoff no longer eligible; inspect the saved report in Intent.");
      this.authorize(fresh.note, reported, input.claimToken, "status_replay");
      const { result, lease: finished, live } = await this.finish(fresh, file, reported, input.status, false);
      let notification: NotificationOutcome = { status: "not_requested" };
      if (message !== undefined) {
        if (finished.notification.status === "notified")
          notification = { status: "notified", receipt: { ...finished.notification.receipt, alreadyNotified: true } };
        else if (finished.notification.status === "sending")
          notification = { status: "uncertain" };
        else if (!live || !atSettlementGeneration(live.note, finished))
          notification = { status: "not_sent", reason: "Intent settlement generation could not be confirmed; inspect the handoff." };
        else {
          try {
            const authorized = this.authorize(live.note, finished, input.claimToken, "notify");
            const receipt = await this.queueNotification(live, file, authorized, input.claimToken, message);
            notification = { status: "notified", receipt };
          } catch (err) {
            if (err instanceof OwnerRetired) notification = { status: "owner_retired" };
            else if (err instanceof NotificationUncertain) notification = { status: "uncertain" };
            else notification = { status: "not_sent", reason: "Owner unavailable or notification refused; inspect the handoff." };
          }
        }
      }
      return { ...result, report, notification };
    });
  }

  private async finish(
    ctx: ResolvedHandoffNote, file: LeaseFile, lease: ConfirmedLease, status: FinishStatus,
    allowWithoutReport: boolean,
  ) {
    if (status !== "blocked" && status !== "complete") throw Error("Finish requires complete or blocked.");
    if (lease.phase !== "active") {
      if (settledStatus(lease) !== status || getEffectiveStatus(ctx.note) !== status)
        throw Error("Claim is settled; reopen the task in Intent.");
      const result = this.statusResult(ctx, status);
      if ("concurrentIntentEditWarning" in lease && lease.concurrentIntentEditWarning)
        result.concurrentIntentEditWarning = lease.concurrentIntentEditWarning;
      return { result, lease, live: ctx };
    }
    const { note, workspace } = ctx;
    const report = lease.reportState.state === "confirmed" ? lease.reportState
      : observedReport(note, lease.claimToken);
    const reportState = report && report.state !== "unverifiable" ? report : lease.reportState;
    if (!allowWithoutReport && reportState.state !== "confirmed" && reportState.state !== "legacy_unhashed_present")
      throw Error("report_required: post the claimed report before setting status, or explicitly allowWithoutReport.");
    if (!validRev(note.rev) || !Number.isSafeInteger(note.rev + 1))
      throw Error("Intent note revision unavailable; status was not changed.");
    const expectedRev = note.rev + 1;
    await file.write({ ...lease, finishPending: { status, expectedRev } });
    let result: SetStatusResult;
    try {
      result = await this.changeStatus(ctx, status);
    } catch (err) {
      if (!(err instanceof DefiniteStatusRefusal)) throw finishUncertain();
      await file.write(lease);
      throw err;
    }
    let live: ResolvedHandoffNote | null = null;
    try {
      live = await this.tryGetActiveHandoffNote(workspace, note.id);
    } catch {
      // A successful status RPC with an unavailable readback is not evidence of a clean transition.
    }
    const observedRev = validRev(live?.note.rev) ? live.note.rev : null;
    const settledRev = live && observedRev === expectedRev && getEffectiveStatus(live.note) === status
      ? expectedRev : null;
    if (settledRev === null) result.concurrentIntentEditWarning = { expectedRev, observedRev };
    const finished: ConfirmedLease = {
      ...lease, phase: status === "blocked" ? "settled_blocked" : "settled_complete",
      reportState, settledRev, concurrentIntentEditWarning: result.concurrentIntentEditWarning,
    };
    await file.write(finished);
    return { result, lease: finished, live };
  }

  private statusResult({ workspace, note }: Pick<ResolvedHandoffNote, "workspace" | "note">, status: HandoffStatus, promotedToTask = false): SetStatusResult {
    return { ok: true, noteId: note.id, workspaceId: workspace.id, status, promotedToTask };
  }

  private async changeStatus(
    { workspace, note }: ResolvedHandoffNote,
    status: HandoffStatus,
  ): Promise<SetStatusResult> {
    assertStatus(status);

    let promotedToTask = false;

    try {
      const response = await this.client.call<{ ok: boolean; status: string }>(
        "task.updateNoteStatus",
        {
          workspaceId: workspace.id,
          noteId: note.id,
          status,
        },
      );
      if (!response.ok || response.status !== status) {
        throw new Error(
          "Intent declined the requested status change; read the handoff again.",
        );
      }
    } catch (err) {
      const notTask = "Note is not a task. Use markAsTask() first.";
      if (err instanceof IntentdRpcError && err.code === -32603 &&
          (err.data ?? err.rpcMessage) === notTask) {
        const live = await this.tryGetActiveHandoffNote(workspace, note.id).catch((readError: unknown) => {
          if (readError instanceof IntentdPreSpawnError)
            throw new DefiniteStatusRefusal(readError.message, { cause: readError });
          throw readError;
        });
        if (!live || getEffectiveStatus(live.note) !== getEffectiveStatus(note) ||
            isHeldOrClosed(getEffectiveStatus(live.note)) || live.note.rev !== note.rev)
          throw new DefiniteStatusRefusal("Intent changed before task promotion; no status was written.");
        try {
          const response = await this.client.call<{ ok: boolean; status: string }>("task.markAsTask", {
            workspaceId: workspace.id, noteId: note.id, status,
          });
          if (!response.ok || response.status !== status)
            throw Error("Intent did not confirm task promotion.");
          promotedToTask = true;
        } catch (promotionError) {
          if (promotionError instanceof IntentdPreSpawnError ||
              (promotionError instanceof IntentdRpcError && promotionError.code === -32603 &&
                promotionError.data === `Note not found: ${note.id}`))
            throw new DefiniteStatusRefusal(promotionError.message, { cause: promotionError });
          throw promotionError;
        }
      } else {
        if (definiteRefusal(err, note.id)) throw new DefiniteStatusRefusal(String(err), { cause: err });
        throw err;
      }
    }

    return this.statusResult({ workspace, note }, status, promotedToTask);
  }

  private validateMessage(message: string): string {
    if (message.includes("\0")) throw Error("Notification message must not contain NUL bytes.");
    const trimmed = message.trim();
    if (!trimmed) throw Error("Notification message must not be empty.");
    if (trimmed.length > this.config.maxMessageChars)
      throw Error(`Notification message exceeds maximum length (${trimmed.length} > ${this.config.maxMessageChars} chars).`);
    return trimmed;
  }

  notifyAgent(input: WriteInput & { message: string }): Promise<NotifyAgentResult> {
    return this.withNote(input.noteId, async (ctx, file, current) => {
      const lease = this.authorize(ctx.note, current, input.claimToken, "notify");
      return this.queueNotification(ctx, file, lease, input.claimToken, this.validateMessage(input.message));
    });
  }

  private async queueNotification(
    { workspace, note }: ResolvedHandoffNote,
    file: LeaseFile, lease: ConfirmedLease | null, token: string | undefined, message: string,
  ): Promise<NotifyAgentResult> {
    if (lease?.notification.status === "notified")
      return { ...lease.notification.receipt, alreadyNotified: true };
    if (lease?.notification.status === "sending") throw uncertainNotification();

    const ownerOf = (record: NoteRecord) => resolveOwnerAgent(
      parseHandoffContent(record.content ?? "").frontmatter.ownerAgentId,
      record.metadata?.task?.assignedAgentIds,
    ).ownerAgentId;
    const ownerAgentId = ownerOf(note);
    if (!ownerAgentId)
      throw Error(`Handoff note '${note.id}' does not specify a valid owning agent (owner_agent_id in frontmatter or a single assigned task agent).`);

    let agent: AgentRecord;
    try {
      const result = await this.client.call<{ agent: AgentRecord }>("agent.get", {
        agentId: ownerAgentId, workspaceId: workspace.id,
      });
      agent = result.agent;
    } catch (err) {
      if (err instanceof IntentdRpcError)
        throw Error(`Owning agent '${ownerAgentId}' could not be loaded: ${err.rpcMessage}`);
      throw err;
    }
    if (!agent || agent.id !== ownerAgentId || agent.workspaceId !== workspace.id)
      throw Error(`Owning agent '${ownerAgentId}' does not belong to workspace '${workspace.id}'.`);
    if (agent.retiredAt) throw new OwnerRetired(`Owning agent '${ownerAgentId}' is retired and cannot be notified.`);

    const live = await this.tryGetActiveHandoffNote(workspace, note.id);
    if (!live || ownerOf(live.note) !== ownerAgentId)
      throw Error("Handoff owner changed before notification.");
    this.authorize(live.note, lease, token, "notify");
    const noteTitle = live.note.title?.trim() || note.id;
    const formattedContent = `[Gemini Handoff Update — noteId: ${note.id} (${noteTitle})]\n\n${message}`;
    if (lease) await file.write({ ...lease, notification: { status: "sending" } });
    try {
      const queued = await this.client.call<{
        success: boolean;
        queuedMessage?: { id?: string; position?: number };
        turnId?: string;
      }>("agent.queueMessage", {
        agentId: ownerAgentId, workspaceId: workspace.id, content: formattedContent,
        messageMetadata: { source: "intent-bridge", handoffNoteId: note.id },
      });
      if (queued?.success !== true) throw Error("Intent did not confirm notification delivery.");
      const receipt: NotifyAgentResult = {
        ok: true, noteId: note.id, workspaceId: workspace.id, agentId: ownerAgentId,
        agentName: agent.name ?? null, queuedMessageId: queued.queuedMessage?.id ?? null,
        turnId: queued.turnId ?? null, position: queued.queuedMessage?.position ?? null,
      };
      if (lease)
        await file.write({
          ...lease,
          notification: { status: "notified", notifiedAt: this.nowFn().toISOString(), receipt },
        });
      return receipt;
    } catch (err) {
      if (!lease) throw err;
      if (definiteRefusal(err)) {
        await file.write(lease);
        throw err;
      }
      throw uncertainNotification();
    }
  }

  private async listAllowedWorkspaces(
    filterWorkspaceId?: string,
  ): Promise<WorkspaceRecord[]> {
    if (
      filterWorkspaceId &&
      this.config.workspaceAllowlist &&
      !this.config.workspaceAllowlist.has(filterWorkspaceId)
    ) {
      throw new Error(
        `Workspace '${filterWorkspaceId}' is not permitted by the intent-bridge config allowlist.`,
      );
    }

    if (this.config.workspaceAllowlist?.size === 0) return [];
    const result: WorkspaceRecord[] = [];
    let nextToken: string | null | undefined;
    let pages = 0;

    do {
      pages += 1;
      const response = await this.client.call<{
        workspaces?: WorkspaceRecord[];
        nextToken?: string | null;
      }>("workspace.list", {
        includeArchived: false,
        includeRetired: false,
        limit: 100,
        ...(nextToken ? { nextToken } : {}),
      });

      for (const ws of response.workspaces ?? []) {
        if (!isWorkspaceActive(ws)) {
          continue;
        }
        if (
          this.config.workspaceAllowlist &&
          !this.config.workspaceAllowlist.has(ws.id)
        ) {
          continue;
        }
        if (filterWorkspaceId && ws.id !== filterWorkspaceId) {
          continue;
        }
        result.push(ws);
      }

      nextToken = response.nextToken;
    } while (nextToken && pages < this.config.maxListPages);
    if (nextToken)
      throw new Error("Workspace scan limit reached; lookup is incomplete.");
    return result;
  }

  private async listWorkspaceNotesSlim(
    workspaceId: string,
  ): Promise<NoteRecord[]> {
    const notes: NoteRecord[] = [];
    let nextToken: string | null | undefined;
    let pages = 0;

    do {
      pages += 1;
      const response = await this.client.call<{
        notes?: NoteRecord[];
        nextToken?: string | null;
      }>("note.list", {
        workspaceId,
        projection: "slim",
        limit: 200,
        ...(nextToken ? { nextToken } : {}),
      });

      for (const note of response.notes ?? []) {
        notes.push(note);
      }

      nextToken = response.nextToken;
    } while (nextToken && pages < this.config.maxListPages);
    if (nextToken)
      throw new Error("Note scan limit reached; lookup is incomplete.");
    return notes;
  }

  private async resolveHandoffNote(rawNoteId: string): Promise<ResolvedHandoffNote> {
    const noteId = validateNoteId(rawNoteId);
    const workspace = await this.resolveWorkspaceForNote(noteId);
    const resolved = await this.tryGetActiveHandoffNote(workspace, noteId);
    if (!resolved) throw Error(`Handoff note '${noteId}' is no longer eligible.`);
    return resolved;
  }

  private async resolveWorkspaceForNote(noteId: string): Promise<WorkspaceRecord> {
    const cachedId = this.noteWorkspaceCache.get(noteId);
    if (cachedId !== undefined) {
      if (!this.config.workspaceAllowlist || this.config.workspaceAllowlist.has(cachedId)) {
        const active = await this.listAllowedWorkspaces(cachedId);
        if (active.length === 1) {
          const live = await this.tryGetActiveHandoffNote(active[0]!, noteId);
          if (live) {
            return active[0]!;
          }
        }
      }
      this.noteWorkspaceCache.delete(noteId);
    }

    const workspaces = await this.listAllowedWorkspaces();
    const scanned = await mapConcurrent(workspaces, 8, async (ws) => {
      const notes = await this.listWorkspaceNotesSlim(ws.id);
      const matched = notes.some(
        (note) => note.id === noteId && note.isArchived !== true && hasHandoffTag(note.tags),
      );
      return matched ? ws : null;
    });
    const matches = scanned.filter((ws): ws is WorkspaceRecord => ws !== null);

    if (matches.length === 0) {
      throw new HandoffLookupError(
        `Handoff note '${noteId}' not found (must exist in an active allowed workspace, not be archived, and carry tag '${HANDOFF_TAG}').`,
      );
    }
    if (matches.length > 1) {
      throw new HandoffLookupError(
        `Ambiguous handoff noteId '${noteId}' matched multiple active workspaces.`,
      );
    }

    this.noteWorkspaceCache.set(noteId, matches[0]!.id);
    return matches[0]!;
  }

  private async tryGetActiveHandoffNote(
    workspace: WorkspaceRecord,
    noteId: string,
  ): Promise<ResolvedHandoffNote | null> {
    try {
      const res = await this.client.call<{ note: NoteRecord }>("note.get", {
        workspaceId: workspace.id,
        noteId,
        // Reconciliation needs the original handoff, a full UTF-8 report and its framing markers.
        maxContentBytes: this.config.maxNoteBytes + 3 * this.config.maxReportChars + 1024,
      });
      const note = res.note;
      if (!note || note.id !== noteId || (note.workspaceId !== undefined && note.workspaceId !== workspace.id) ||
          note.isArchived === true || !hasHandoffTag(note.tags)) {
        return null;
      }
      return {
        workspace,
        workspaceFolder: resolveWorkspaceFolder(workspace),
        note,
      };
    } catch (err) {
      if (err instanceof IntentdRpcError && err.code === -32602) {
        return null;
      }
      throw err;
    }
  }
}
