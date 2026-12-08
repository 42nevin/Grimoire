import type { BridgeConfig } from "./config.js";
import { randomUUID } from "node:crypto";
import { isAbsolute, relative } from "node:path";
import { LeaseFile, LockBusy, unresolved, type ActiveLease, type ConfirmedLease, type Lease } from "./leases.js";
import {
  CLOSED_TASK_STATUSES,
  HANDOFF_STATUSES,
  HANDOFF_TAG,
  type HandoffStatus,
  claimMarker,
  formatReportAppend,
  peelClaimReport,
  redactClaimMarkers,
  mergeAcceptanceCriteria,
  parseHandoffContent,
  resolveOwnerAgent,
  resolveWorkspaceFolder,
  validateNoteId,
} from "./handoff.js";
import { IntentdRpcError, type IntentdClient } from "./rpc.js";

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
type ClaimResult =
  | { claimed: false; reason: string }
  | {
      claimed: true;
      claimToken: string;
      leaseExpiresAt: string;
      handoff: ReadHandoffResult;
    };
const pending = (status: string) =>
  status === "open" || status === "not_started";
const isHeldOrClosed = (status: string) => status === "blocked" || CLOSED_TASK_STATUSES.has(status);
const validRev = (rev: number | undefined): rev is number =>
  rev !== undefined && Number.isSafeInteger(rev) && rev >= 0;
const settledStatus = (lease: ConfirmedLease) =>
  lease.phase === "settled_complete" ? "complete"
    : lease.phase === "settled_blocked" ? "blocked" : undefined;

function leaseState(note: NoteRecord, lease: Lease | null, now: number): LeaseState {
  if (!lease) return "unclaimed";
  if (unresolved(lease)) return "uncertain";
  const status = getEffectiveStatus(note);
  if (pending(status) && validRev(note.rev) && note.rev > lease.claimedRev)
    return "unclaimed"; // An explicit Intent reopen supersedes the old attempt.
  if (isHeldOrClosed(status)) return "unclaimed";
  return now < Date.parse(lease.leaseExpiresAt) ? "active" : "stale";
}

class DefiniteStatusRefusal extends Error {}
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
export class HandoffBridgeService {
  readonly config: BridgeConfig;
  private readonly client: IntentdClient;
  private readonly nowFn: () => Date;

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
      workspaceTitle: workspace.title?.trim() || workspace.id,
      title: note.title?.trim() || "(untitled)",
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
  claimHandoff(input: { noteId: string; takeoverStale?: boolean }) {
    return this.claimScoped(input.noteId, input.takeoverStale, {});
  }
  private async claimScoped(
    noteId: string,
    takeover: boolean | undefined,
    scope: Scope,
  ): Promise<ClaimResult> {
    try {
      return await this.withNote<ClaimResult>(
        noteId,
        async (ctx, file, old) => {
          const { note, workspace } = ctx;
          if (
            (scope.workspaceId && workspace.id !== scope.workspaceId) ||
            !matchesFolder(scope.workspaceFolder, ctx.workspaceFolder)
          )
            return { claimed: false, reason: "workspace_changed" };
          const status = getEffectiveStatus(note);
          const now = this.nowFn();
          if (unresolved(old))
            return { claimed: false, reason: "claim_outcome_uncertain" };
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
          const handoff = await this.describe(ctx, budget);
          const result = { ...envelope, handoff: { ...handoff, status: "in_progress" } };
          if (status === "in_progress") {
            const live = await this.tryGetActiveHandoffNote(workspace, note.id);
            if (!live || getEffectiveStatus(live.note) !== status || live.note.rev !== checkedRev)
              return { claimed: false, reason: "intent_changed" };
            await file.write(lease);
            return result;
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
          return result;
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
      claimedRev, notification: { status: "ready" },
    };
  }

  private authorize(
    note: NoteRecord,
    lease: Lease | null,
    token?: string,
    operation: "write" | "report_replay" | "status_replay" | "notify" = "write",
  ): ConfirmedLease | null {
    if (unresolved(lease)) throw Error("claim_outcome_uncertain: reconcile before writing.");
    const now = this.nowFn().getTime();
    const status = getEffectiveStatus(note);
    const settlementMatches = lease && settledStatus(lease) === status;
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
      return lease;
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
      if (unresolved(lease)) throw Error("claim_outcome_uncertain: reconcile before resuming.");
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

  reconcileHandoff(noteId: string, daemonRestarted: boolean) {
    return this.withNote(noteId, async ({ note }, file, lease) => {
      if (!unresolved(lease)) throw Error("No unresolved claim for this note.");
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

  postReport(
    input: WriteInput & { markdown: string },
  ): Promise<PostReportResult> {
    return this.withNote(
      input.noteId,
      async ({ workspace, note }, _file, current) => {
        const lease = this.authorize(note, current, input.claimToken, "report_replay");
        const now = this.nowFn();
        if (lease && note.content?.includes(claimMarker(lease.claimToken)))
          return {
            ok: true, alreadyPosted: true, noteId: note.id, workspaceId: workspace.id,
            appendedChars: 0, timestamp: now.toISOString(),
          };
        if (lease && note.contentTruncated)
          throw Error("Cannot verify report marker in a truncated note.");
        if (lease && lease.phase !== "active")
          throw Error("Claim is settled; cannot append a new report.");
        const formatted = formatReportAppend(input.markdown, this.config.maxReportChars, now, lease?.claimToken);

        await this.client.call("note.add", {
          workspaceId: workspace.id,
          noteId: note.id,
          content: formatted,
          position: "end",
        });

        return {
          ok: true,
          noteId: note.id,
          workspaceId: workspace.id,
          appendedChars: formatted.length,
          timestamp: now.toISOString(),
        };
      },
    );
  }

  setStatus(
    input: WriteInput & { status: HandoffStatus },
  ): Promise<SetStatusResult> {
    return this.withNote(input.noteId, async (ctx, file, lease) => {
      const live = getEffectiveStatus(ctx.note);
      const held = this.authorize(ctx.note, lease, input.claimToken,
        input.status === live ? "status_replay" : "write");
      if (held && live === input.status)
        return {
          ok: true,
          noteId: ctx.note.id,
          workspaceId: ctx.workspace.id,
          status: input.status,
          promotedToTask: false,
        };
      if (held && live !== "in_progress")
        throw Error("Claim is settled; reopen the task in Intent.");
      const result = await this.changeStatus(ctx, input.status);
      if (held && input.status !== "in_progress") {
        await file.write({
          ...held,
          phase: input.status === "blocked" ? "settled_blocked" : "settled_complete",
        });
      } else if (!held && lease && input.status === "in_progress") {
        // A manual restart must not resurrect the previous worker's token.
        await file.forget();
      }
      return result;
    });
  }
  private async changeStatus(
    { workspace, note }: ResolvedHandoffNote,
    status: HandoffStatus,
  ): Promise<SetStatusResult> {
    if (!VALID_STATUS_SET.has(status)) {
      throw new Error(
        `Invalid status '${String(status)}': expected one of ${HANDOFF_STATUSES.join(", ")}.`,
      );
    }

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
        const live = await this.tryGetActiveHandoffNote(workspace, note.id);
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
          if (promotionError instanceof IntentdRpcError && promotionError.code === -32603 &&
              promotionError.data === `Note not found: ${note.id}`)
            throw new DefiniteStatusRefusal(promotionError.message);
          throw promotionError;
        }
      } else {
        if (err instanceof IntentdRpcError && (err.code === -32601 ||
            (err.code === -32602 && (err.data as { code?: unknown } | undefined)?.code === "not-found")))
          throw new DefiniteStatusRefusal(err.message);
        throw err;
      }
    }

    return {
      ok: true,
      noteId: note.id,
      workspaceId: workspace.id,
      status,
      promotedToTask,
    };
  }

  async notifyAgent(
    input: WriteInput & { message: string },
  ): Promise<NotifyAgentResult> {
    if (input.message.includes("\0")) {
      throw new Error("Notification message must not contain NUL bytes.");
    }
    const trimmedMessage = input.message.trim();
    if (trimmedMessage.length === 0) {
      throw new Error("Notification message must not be empty.");
    }
    if (trimmedMessage.length > this.config.maxMessageChars) {
      throw new Error(
        `Notification message exceeds maximum length (${trimmedMessage.length} > ${this.config.maxMessageChars} chars).`,
      );
    }

    return this.withNote(
      input.noteId,
      async ({ workspace, note }, file, current) => {
        const lease = this.authorize(note, current, input.claimToken, "notify");
        if (lease?.notification.status === "notified")
          return { ...lease.notification.receipt, alreadyNotified: true };
        if (lease?.notification.status === "sending")
          throw Error(
            "Notification outcome uncertain; inspect the owner's queue before taking manual action.",
          );
        const parsed = parseHandoffContent(
          typeof note.content === "string" ? note.content : "",
        );
        const { ownerAgentId } = resolveOwnerAgent(
          parsed.frontmatter.ownerAgentId,
          note.metadata?.task?.assignedAgentIds,
        );

        if (!ownerAgentId) {
          throw new Error(
            `Handoff note '${note.id}' does not specify a valid owning agent (owner_agent_id in frontmatter or a single assigned task agent).`,
          );
        }

        let agent: AgentRecord;
        try {
          const agentRes = await this.client.call<{ agent: AgentRecord }>(
            "agent.get",
            {
              agentId: ownerAgentId,
              workspaceId: workspace.id,
            },
          );
          agent = agentRes.agent;
        } catch (err) {
          if (err instanceof IntentdRpcError) {
            throw new Error(
              `Owning agent '${ownerAgentId}' could not be loaded: ${err.rpcMessage}`,
            );
          }
          throw err;
        }

        if (!agent || agent.workspaceId !== workspace.id) {
          throw new Error(
            `Owning agent '${ownerAgentId}' does not belong to workspace '${workspace.id}'.`,
          );
        }
        if (agent.retiredAt) {
          throw new Error(
            `Owning agent '${ownerAgentId}' is retired and cannot be notified.`,
          );
        }

        const noteTitle = note.title?.trim() || note.id;
        const formattedContent = `[Gemini Handoff Update — noteId: ${note.id} (${noteTitle})]\n\n${trimmedMessage}`;

        if (lease) {
          // Owner lookup can outlive a short TTL. Recheck before reserving delivery.
          this.authorize(note, lease, input.claimToken, "notify");
          await file.write({ ...lease, notification: { status: "sending" } });
        }
        const queued = await this.client.call<{
          success: boolean;
          queuedMessage?: { id?: string; position?: number };
          turnId?: string;
        }>("agent.queueMessage", {
          agentId: ownerAgentId,
          workspaceId: workspace.id,
          content: formattedContent,
          messageMetadata: {
            source: "intent-bridge",
            handoffNoteId: note.id,
          },
        });

        if (!queued.success)
          throw new Error("Intent did not confirm notification delivery.");
        const receipt: NotifyAgentResult = {
          ok: true,
          noteId: note.id,
          workspaceId: workspace.id,
          agentId: ownerAgentId,
          agentName: agent.name ?? null,
          queuedMessageId: queued.queuedMessage?.id ?? null,
          turnId: queued.turnId ?? null,
          position: queued.queuedMessage?.position ?? null,
        };
        if (lease)
          await file.write({
            ...lease,
            notification: { status: "notified", notifiedAt: this.nowFn().toISOString(), receipt },
          });
        return receipt;
      },
    );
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
    const workspaces = await this.listAllowedWorkspaces();

    const matches: WorkspaceRecord[] = [];
    for (const ws of workspaces) {
      const notes = await this.listWorkspaceNotesSlim(ws.id);
      for (const note of notes) {
        if (
          note.id === noteId &&
          note.isArchived !== true &&
          hasHandoffTag(note.tags)
        ) {
          matches.push(ws);
        }
      }
    }

    if (matches.length === 0) {
      throw new Error(
        `Handoff note '${noteId}' not found (must exist in an active allowed workspace, not be archived, and carry tag '${HANDOFF_TAG}').`,
      );
    }
    if (matches.length > 1) {
      throw new Error(
        `Ambiguous handoff noteId '${noteId}' matched multiple active workspaces.`,
      );
    }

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
        maxContentBytes: this.config.maxNoteBytes,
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
