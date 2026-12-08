import type { BridgeConfig } from "./config.js";
import { randomUUID } from "node:crypto";
import { isAbsolute, relative } from "node:path";
import { LeaseFile, LockBusy, type Lease } from "./leases.js";
import {
  CLOSED_TASK_STATUSES,
  HANDOFF_STATUSES,
  HANDOFF_TAG,
  type HandoffStatus,
  formatReportAppend,
  mergeAcceptanceCriteria,
  parseHandoffContent,
  resolveOwnerAgent,
  resolveWorkspaceFolder,
  truncateText,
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

type LeaseState = "unclaimed" | "active" | "stale";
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
function reopened(note: NoteRecord, lease: Lease) {
  return (
    pending(getEffectiveStatus(note)) && (note.rev ?? -1) > lease.claimedRev
  );
}
function leaseState(
  note: NoteRecord,
  lease: Lease | null,
  now: number,
): LeaseState {
  if (
    !lease ||
    reopened(note, lease) ||
    !["open", "not_started", "in_progress"].includes(getEffectiveStatus(note))
  )
    return "unclaimed";
  return now < Date.parse(lease.leaseExpiresAt) ? "active" : "stale";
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
          this.config.stateDir,
          ws.id,
          note.id,
        ).read();
        const state = leaseState(note, lease, this.nowFn().getTime());
        if (filter === "claimable" && state === "active") continue;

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
  }: ResolvedHandoffNote): Promise<ReadHandoffResult> {
    const rawContent = (note.content ?? "").replace(
      /<!-- intent-bridge-claim: [a-f0-9-]+ -->/g,
      "<!-- claimed report -->",
    );
    const parsed = parseHandoffContent(rawContent);
    const acceptanceCriteria = mergeAcceptanceCriteria(
      note.metadata?.task?.acceptanceCriteria,
      parsed.acceptanceCriteria,
    );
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

    // Reserve budget for envelope fields so total JSON output stays under maxOutputChars.
    const envelopeBase: Omit<
      ReadHandoffResult,
      "content" | "contentTruncated"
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
      acceptanceCriteria,
      updatedAt: note.updatedAt ?? null,
    };
    const overhead = JSON.stringify({
      ...envelopeBase,
      content: "",
      contentTruncated: false,
    }).length;
    const contentBudget = Math.max(
      512,
      this.config.maxOutputChars - overhead - 256,
    );
    const truncated = truncateText(rawContent, contentBudget);

    return {
      ...envelopeBase,
      content: truncated.text,
      contentTruncated: truncated.truncated || Boolean(note.contentTruncated),
    };
  }

  private async withNote<T>(
    noteId: string,
    action: (
      ctx: ResolvedHandoffNote,
      file: LeaseFile,
      lease: Lease | null,
    ) => Promise<T>,
  ) {
    const { workspace, note } = await this.resolveHandoffNote(noteId);
    const file = new LeaseFile(this.config.stateDir, workspace.id, note.id);
    return file.locked(async () => {
      const live = await this.tryGetActiveHandoffNote(workspace, note.id);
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
          const state = leaseState(note, old, now.getTime());
          if (!(
            (pending(status) && state !== "active") ||
            (takeover && status === "in_progress" && state === "stale")
          ))
            return {
              claimed: false,
              reason: state === "active" ? "already_claimed" : "not_claimable",
            };
          if (
            note.rev == null ||
            !Number.isSafeInteger(note.rev) ||
            note.rev < 0
          )
            throw Error("Intent note revision unavailable");
          const lease: Lease = {
            workspaceId: workspace.id,
            noteId: note.id,
            claimToken: randomUUID(),
            claimedAt: now.toISOString(),
            leaseExpiresAt: new Date(
              now.getTime() + this.config.leaseTtlMs,
            ).toISOString(),
            claimedRev: note.rev,
            status: "ready",
          };
          const handoff = await this.describe(ctx);
          const result = {
            claimed: true as const,
            claimToken: lease.claimToken,
            leaseExpiresAt: lease.leaseExpiresAt,
            handoff: { ...handoff, status: "in_progress" },
          };
          if (
            JSON.stringify(result).length > this.config.maxOutputChars ||
            handoff.contentTruncated
          )
            throw Error(
              "Shorten the handoff before claiming; the full task must fit in one result.",
            );
          // Reserve before the RPC: an ambiguous transition can be recovered after TTL.
          await file.write(lease);
          if (status !== "in_progress")
            await this.changeStatus(ctx, "in_progress");
          const live = await this.tryGetActiveHandoffNote(workspace, note.id);
          if (
            !live ||
            getEffectiveStatus(live.note) !== "in_progress" ||
            live.note.rev == null
          )
            throw Error(
              "Intent did not confirm the claim. Inspect the note before retrying.",
            );
          await file.write({ ...lease, claimedRev: live.note.rev });
          return result;
        },
      );
    } catch (e) {
      if (e instanceof LockBusy) return { claimed: false, reason: "busy" };
      throw e;
    }
  }
  private authorize(
    note: NoteRecord,
    lease: Lease | null,
    token?: string,
  ): Lease | null {
    const now = this.nowFn().getTime();
    if (token !== undefined) {
      if (
        !lease ||
        token !== lease.claimToken ||
        now >= Date.parse(lease.leaseExpiresAt) ||
        !["in_progress", "complete", "blocked"].includes(
          getEffectiveStatus(note),
        )
      )
        throw Error("Invalid, expired, or superseded claim token.");
      return lease;
    }
    if (leaseState(note, lease, now) === "active")
      throw Error("This handoff requires its claim token.");
    return null;
  }
  postReport(
    input: WriteInput & { markdown: string },
  ): Promise<PostReportResult> {
    return this.withNote(
      input.noteId,
      async ({ workspace, note }, _file, current) => {
        const lease = this.authorize(note, current, input.claimToken);
        const now = this.nowFn();
        let formatted = formatReportAppend(
          input.markdown,
          this.config.maxReportChars,
          now,
        );
        if (lease) {
          const marker =
            "<!-- intent-bridge-claim: " + lease.claimToken + " -->";
          if (note.content?.includes(marker))
            return {
              ok: true,
              alreadyPosted: true,
              noteId: note.id,
              workspaceId: workspace.id,
              appendedChars: 0,
              timestamp: now.toISOString(),
            };
          if (note.contentTruncated)
            throw Error("Cannot verify report marker in a truncated note.");
          if (getEffectiveStatus(note) !== "in_progress")
            throw Error("Claim is settled; cannot append a new report.");
          formatted += marker + "\n";
        }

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
      const held = this.authorize(ctx.note, lease, input.claimToken);
      const live = getEffectiveStatus(ctx.note);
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
      // A manual restart must not resurrect the previous worker's token.
      if (!held && lease && input.status === "in_progress") await file.forget();
      return this.changeStatus(ctx, input.status);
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
      if (
        err instanceof IntentdRpcError &&
        /not a task/i.test(
          typeof err.data === "string" ? err.data : err.rpcMessage,
        )
      ) {
        await this.client.call("task.markAsTask", {
          workspaceId: workspace.id,
          noteId: note.id,
          status,
        });
        promotedToTask = true;
      } else {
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
        const lease = this.authorize(note, current, input.claimToken);
        if (lease?.status === "notified")
          return { ...lease.receipt, alreadyNotified: true };
        if (lease?.status === "sending")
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
          this.authorize(note, lease, input.claimToken);
          await file.write({ ...lease, status: "sending" });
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
            status: "notified",
            notifiedAt: this.nowFn().toISOString(),
            receipt,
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
        `Workspace '${filterWorkspaceId}' is not permitted by INTENT_BRIDGE_WORKSPACE_ALLOWLIST.`,
      );
    }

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

  private async resolveHandoffNote(
    rawNoteId: string,
  ): Promise<ResolvedHandoffNote> {
    const noteId = validateNoteId(rawNoteId);
    const workspaces = await this.listAllowedWorkspaces();

    const matches: Array<{ workspace: WorkspaceRecord; note: NoteRecord }> = [];
    for (const ws of workspaces) {
      const notes = await this.listWorkspaceNotesSlim(ws.id);
      for (const note of notes) {
        if (
          note.id === noteId &&
          note.isArchived !== true &&
          hasHandoffTag(note.tags)
        ) {
          matches.push({ workspace: ws, note });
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

    const targetWorkspace = matches[0]!.workspace;
    const resolved = await this.tryGetActiveHandoffNote(
      targetWorkspace,
      noteId,
    );
    if (!resolved) {
      throw new Error(
        `Handoff note '${noteId}' is no longer eligible (archived or missing tag '${HANDOFF_TAG}').`,
      );
    }
    return resolved;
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
      if (!note || note.isArchived === true || !hasHandoffTag(note.tags)) {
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
