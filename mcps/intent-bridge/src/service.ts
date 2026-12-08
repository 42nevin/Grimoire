import type { BridgeConfig } from "./config.js";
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

function getEffectiveStatus(note: NoteRecord, parsedStatus?: string): string {
  const metaStatus = note.metadata?.task?.status;
  if (typeof metaStatus === "string" && metaStatus.trim().length > 0) {
    return metaStatus.trim();
  }
  if (typeof parsedStatus === "string" && parsedStatus.trim().length > 0) {
    return parsedStatus.trim();
  }
  return "open";
}

/** Domain service backing the five intent-bridge MCP tools. */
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

  async listHandoffs(input?: {
    includeCompleted?: boolean;
    workspaceId?: string;
  }): Promise<ListHandoffsResult> {
    const includeCompleted = Boolean(input?.includeCompleted);
    const filterWorkspaceId = input?.workspaceId?.trim();
    const workspaces = await this.listAllowedWorkspaces(
      filterWorkspaceId && filterWorkspaceId.length > 0
        ? filterWorkspaceId
        : undefined,
    );

    const discovered: HandoffSummary[] = [];

    for (const ws of workspaces) {
      const notes = await this.listWorkspaceNotesSlim(ws.id);
      const workspaceFolder = resolveWorkspaceFolder(ws);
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

        if (!includeCompleted && CLOSED_TASK_STATUSES.has(status)) {
          continue;
        }

        discovered.push({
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

    const capped: HandoffSummary[] = [];
    let truncated = false;
    let runningBytes = 64; // reserve space for total and truncation metadata

    for (const entry of discovered) {
      const entryLen = JSON.stringify(entry).length + (capped.length > 0 ? 1 : 0);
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
    const { workspace, workspaceFolder, note } = await this.resolveHandoffNote(
      input.noteId,
    );

    const rawContent = typeof note.content === "string" ? note.content : "";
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
        const res = await this.client.call<{ agent: AgentRecord }>("agent.get", {
          agentId: ownerAgentId,
          workspaceId: workspace.id,
        });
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

    const status = getEffectiveStatus(note, parsed.frontmatter.status);
    const targetFolder = parsed.frontmatter.workspaceFolder ?? workspaceFolder;

    // Reserve budget for envelope fields so total JSON output stays under maxOutputChars.
    const envelopeBase: Omit<ReadHandoffResult, "content" | "contentTruncated"> = {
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
    const contentBudget = Math.max(512, this.config.maxOutputChars - overhead - 256);
    const truncated = truncateText(rawContent, contentBudget);

    return {
      ...envelopeBase,
      content: truncated.text,
      contentTruncated: truncated.truncated || Boolean(note.contentTruncated),
    };
  }

  async postReport(input: {
    noteId: string;
    markdown: string;
  }): Promise<PostReportResult> {
    const now = this.nowFn();
    const formatted = formatReportAppend(
      input.markdown,
      this.config.maxReportChars,
      now,
    );
    const { workspace, note } = await this.resolveHandoffNote(input.noteId);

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
  }

  async setStatus(input: {
    noteId: string;
    status: HandoffStatus;
  }): Promise<SetStatusResult> {
    if (!VALID_STATUS_SET.has(input.status)) {
      throw new Error(
        `Invalid status '${String(input.status)}': expected one of ${HANDOFF_STATUSES.join(", ")}.`,
      );
    }

    const { workspace, note } = await this.resolveHandoffNote(input.noteId);
    let promotedToTask = false;

    try {
      const response = await this.client.call<{ok: boolean; status: string}>("task.updateNoteStatus", {
        workspaceId: workspace.id,
        noteId: note.id,
        status: input.status,
      });
      if (!response.ok || response.status !== input.status) {
        throw new Error("Intent declined the requested status change; read the handoff again.");
      }
    } catch (err) {
      if (
        err instanceof IntentdRpcError &&
        /not a task/i.test(typeof err.data === "string" ? err.data : err.rpcMessage)
      ) {
        await this.client.call("task.markAsTask", {
          workspaceId: workspace.id,
          noteId: note.id,
          status: input.status,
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
      status: input.status,
      promotedToTask,
    };
  }

  async notifyAgent(input: {
    noteId: string;
    message: string;
  }): Promise<NotifyAgentResult> {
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

    const { workspace, note } = await this.resolveHandoffNote(input.noteId);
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

    if (!queued.success) throw new Error("Intent did not confirm notification delivery.");
    return {
      ok: true,
      noteId: note.id,
      workspaceId: workspace.id,
      agentId: ownerAgentId,
      agentName: agent.name ?? null,
      queuedMessageId: queued.queuedMessage?.id ?? null,
      turnId: queued.turnId ?? null,
      position: queued.queuedMessage?.position ?? null,
    };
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
    if (nextToken) throw new Error("Workspace scan limit reached; lookup is incomplete.");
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
    if (nextToken) throw new Error("Note scan limit reached; lookup is incomplete.");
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
    const resolved = await this.tryGetActiveHandoffNote(targetWorkspace, noteId);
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
