import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import { z } from "zod";
import { MAX_MCP_RESULT_CHARS } from "./config.js";
import { mcpTextResult, noteAccessSchema, noteAppendSchema, noteBatchSchema, truncateText } from "./handoff.js";
import { ScopedNoteError, type HandoffBridgeService } from "./service.js";

function jsonResult(payload: unknown, maxChars: number): CallToolResult {
  const text = JSON.stringify(payload);
  const result = mcpTextResult(text);
  if (text.length > maxChars || JSON.stringify(result).length > MAX_MCP_RESULT_CHARS) {
    return errorResult(
      new Error(
        "Result exceeds the connector limit. Narrow the workspace filter or shorten the handoff note.",
      ),
      maxChars,
    );
  }
  return result;
}

function errorResult(error: unknown, maxChars: number): CallToolResult {
  const message = error instanceof Error ? error.message : String(error);
  return {
    isError: true,
    content: [{ type: "text", text: truncateText(message, maxChars).text }],
  };
}

const scope = {
  workspaceFolder: z.string().min(1).max(4096).regex(/^\//).optional(),
  workspaceId: z.string().trim().min(1).max(128).optional(),
};
const token = z
  .string()
  .uuid()
  .optional()
  .describe("Token returned by the winning claim");
export function createBridgeServer(
  service: HandoffBridgeService,
  assertPolicyCurrent: () => void,
): McpServer {
  const { maxOutputChars, maxReportChars, maxMessageChars } = service.config;

  const server = new McpServer({
    name: "intent-bridge",
    version: "0.1.0",
  });

  server.registerTool(
    "list_handoffs",
    {
      description:
        "List open Intent handoff notes tagged 'gemini-handoff' across active allowed workspaces.",
      inputSchema: {
        workspaceFolder: scope.workspaceFolder,
        filter: z.enum(["claimable", "in_progress", "open", "all"]).optional(),
        includeCompleted: z
          .boolean()
          .optional()
          .describe(
            "Include complete/cancelled handoff notes (default false).",
          ),
        workspaceId: z
          .string()
          .trim()
          .min(1)
          .max(128)
          .optional()
          .describe("Optional workspace ID filter."),
      },
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        const result = await service.listHandoffs(input);
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  server.registerTool(
    "claim_handoff",
    {
      description:
        "Atomically claim one exact handoff. Stop if claimed is false; use the returned token for every write.",
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
      inputSchema: {
        noteId: z.string().trim().min(1).max(128),
        takeoverStale: z.boolean().optional(),
        includeApprovedReadNotes: z.boolean().optional(),
        includeBody: z.boolean().optional(),
      },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        return jsonResult(await service.claimHandoff(input, assertPolicyCurrent), maxOutputChars);
      } catch (e) {
        return errorResult(e, maxOutputChars);
      }
    },
  );
  server.registerTool(
    "claim_next_handoff",
    {
      description:
        "Atomically claim the oldest available handoff in scope. Explicit opt-in required for stale takeover.",
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
      inputSchema: { ...scope, takeoverStale: z.boolean().optional() },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        return jsonResult(
          await service.claimNextHandoff(input),
          maxOutputChars,
        );
      } catch (e) {
        return errorResult(e, maxOutputChars);
      }
    },
  );

  const prerequisiteFields = { noteId: z.string().trim().min(1).max(128) };
  const reason = z.string().trim().min(1).max(maxMessageChars);
  const localMutation = {
    readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false,
  };
  server.registerTool(
    "pause_handoff",
    {
      description: "Pause a claimed handoff for a prerequisite without writing Intent status. Use the same chat to resume.",
      annotations: localMutation,
      inputSchema: { ...prerequisiteFields, claimToken: z.string().uuid(), pauseReason: reason },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        return jsonResult(await service.pauseHandoff(input), maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );
  server.registerTool(
    "resume_handoff",
    {
      description: "Resume a locally paused handoff without writing Intent status. Use only the new token for subsequent writes.",
      annotations: localMutation,
      inputSchema: { ...prerequisiteFields, previousClaimToken: z.string().uuid(), resumeReason: reason },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        return jsonResult(await service.resumeHandoff(input), maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  server.registerTool(
    "read_handoff",
    {
      description:
        "Read a 'gemini-handoff' note's markdown content, acceptance criteria, target folder, and owning Intent agent.",
      inputSchema: {
        noteId: z
          .string()
          .trim()
          .min(1)
          .max(128)
          .describe("The handoff note ID returned by list_handoffs."),
      },
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async ({ noteId }) => {
      try {
        assertPolicyCurrent();
        const result = await service.readHandoff({ noteId });
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  const safeNoteError = (err: unknown) =>
    errorResult(err instanceof ScopedNoteError ? err : new ScopedNoteError("RPC_ERROR"), maxOutputChars);
  server.registerTool(
    "read_note",
    {
      description: "Read one exact note listed in the live handoff's approved_read_notes using the active winning claim token.",
      inputSchema: noteAccessSchema,
      annotations: { ...localMutation, readOnlyHint: true, idempotentHint: true },
    },
    async (input) => {
      try {
        return jsonResult(await service.readNote(input, assertPolicyCurrent), service.config.maxBatchOutputChars);
      } catch (err) {
        return safeNoteError(err);
      }
    },
  );
  server.registerTool(
    "read_notes",
    {
      description: "Read approved notes under one active claim. Omit noteIds for the live list or pass ordered batches sequentially, never in parallel. Check every truncated flag.",
      inputSchema: noteBatchSchema,
      annotations: { ...localMutation, readOnlyHint: true, idempotentHint: true },
    },
    async (input) => {
      try {
        return jsonResult(await service.readNotes(input, assertPolicyCurrent), service.config.maxBatchOutputChars);
      } catch (err) {
        return safeNoteError(err);
      }
    },
  );
  server.registerTool(
    "append_note",
    {
      description: "Append once to an exact ordinary note in approved_append_notes using the active winning claim token. Never retry an uncertain append.",
      inputSchema: noteAppendSchema(maxReportChars),
      annotations: localMutation,
    },
    async (input) => {
      try {
        return jsonResult(await service.appendNote(input, assertPolicyCurrent), maxOutputChars);
      } catch (err) {
        return safeNoteError(err);
      }
    },
  );
  server.registerTool(
    "post_report",
    {
      description:
        "Append a dated Gemini Handoff Report section to the end of a 'gemini-handoff' note without overwriting existing content.",
      inputSchema: {
        noteId: z
          .string()
          .trim()
          .min(1)
          .max(128)
          .describe("The handoff note ID."),
        claimToken: token,
        markdown: z
          .string()
          .min(1)
          .max(maxReportChars)
          .describe(
            "Markdown implementation and verification report to append.",
          ),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        const result = await service.postReport(input);
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  server.registerTool(
    "set_status",
    {
      description:
        "Update a 'gemini-handoff' task note's status to in_progress, complete, or blocked.",
      inputSchema: {
        noteId: z
          .string()
          .trim()
          .min(1)
          .max(128)
          .describe("The handoff note ID."),
        claimToken: token,
        allowWithoutReport: z.boolean().optional().describe("Explicitly finish a claimed task without a report."),
        status: z
          .enum(["in_progress", "complete", "blocked"])
          .describe("Target handoff status."),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: false,
      },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        const result = await service.setStatus(input);
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  server.registerTool(
    "notify_agent",
    {
      description:
        "Queue a review notification to the owning Intent agent recorded on the handoff note.",
      inputSchema: {
        noteId: z
          .string()
          .trim()
          .min(1)
          .max(128)
          .describe("The handoff note ID."),
        claimToken: token,
        message: z
          .string()
          .min(1)
          .max(maxMessageChars)
          .describe(
            "Concise status summary or review request for the owning agent.",
          ),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        const result = await service.notifyAgent(input);
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  server.registerTool(
    "settle_handoff",
    {
      description:
        "For a claimed handoff, append the report, finish the task, and optionally notify its owner. Retry only on the same route with the same report; stop and inspect Intent on uncertainty or a concurrent-edit warning.",
      inputSchema: {
        noteId: z.string().trim().min(1).max(128),
        claimToken: z.string().uuid(),
        markdown: z.string().min(1).max(maxReportChars),
        status: z.enum(["complete", "blocked"]),
        message: z.string().min(1).max(maxMessageChars).optional(),
      },
      annotations: localMutation,
    },
    async (input) => {
      try {
        assertPolicyCurrent();
        return jsonResult(await service.settleHandoff(input), maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  return server;
}
