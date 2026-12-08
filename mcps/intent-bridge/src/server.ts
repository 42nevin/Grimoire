import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import { z } from "zod";
import { truncateText } from "./handoff.js";
import type { HandoffBridgeService } from "./service.js";

function jsonResult(payload: unknown, maxChars: number): CallToolResult {
  const text = JSON.stringify(payload);
  if (text.length > maxChars) {
    return errorResult(new Error("Result exceeds the connector limit. Narrow the workspace filter or shorten the handoff note."), maxChars);
  }
  return {
    content: [{ type: "text", text }],
  };
}

function errorResult(error: unknown, maxChars: number): CallToolResult {
  const message = error instanceof Error ? error.message : String(error);
  return {
    isError: true,
    content: [{ type: "text", text: truncateText(message, maxChars).text }],
  };
}

/** Build an MCP server exposing strictly the 5 intent-bridge handoff tools. */
export function createBridgeServer(service: HandoffBridgeService): McpServer {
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
        includeCompleted: z
          .boolean()
          .optional()
          .describe("Include complete/cancelled handoff notes (default false)."),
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
    async ({ includeCompleted, workspaceId }) => {
      try {
        const result = await service.listHandoffs({
          includeCompleted,
          workspaceId,
        });
        return jsonResult(result, maxOutputChars);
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
        const result = await service.readHandoff({ noteId });
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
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
        markdown: z
          .string()
          .min(1)
          .max(maxReportChars)
          .describe("Markdown implementation and verification report to append."),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
    },
    async ({ noteId, markdown }) => {
      try {
        const result = await service.postReport({ noteId, markdown });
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
    async ({ noteId, status }) => {
      try {
        const result = await service.setStatus({ noteId, status });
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
        message: z
          .string()
          .min(1)
          .max(maxMessageChars)
          .describe("Concise status summary or review request for the owning agent."),
      },
      annotations: {
        readOnlyHint: false,
        destructiveHint: false,
        idempotentHint: false,
        openWorldHint: false,
      },
    },
    async ({ noteId, message }) => {
      try {
        const result = await service.notifyAgent({ noteId, message });
        return jsonResult(result, maxOutputChars);
      } catch (err) {
        return errorResult(err, maxOutputChars);
      }
    },
  );

  return server;
}
