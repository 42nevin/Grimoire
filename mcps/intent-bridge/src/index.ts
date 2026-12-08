#!/usr/bin/env node
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { loadConfig } from "./config.js";
import { IntentdCliClient } from "./rpc.js";
import { createBridgeServer } from "./server.js";
import { HandoffBridgeService } from "./service.js";

async function main(): Promise<void> {
  const config = loadConfig(process.env);
  const client = new IntentdCliClient(config);
  const service = new HandoffBridgeService(client, config);
  const server = createBridgeServer(service);
  const transport = new StdioServerTransport();

  await server.connect(transport);
}

main().catch((err) => {
  const message = err instanceof Error ? err.stack ?? err.message : String(err);
  process.stderr.write(`intent-bridge fatal error: ${message}\n`);
  process.exit(1);
});
