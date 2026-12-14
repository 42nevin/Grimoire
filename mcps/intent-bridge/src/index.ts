#!/usr/bin/env node
import { accessSync, closeSync, constants, fstatSync, openSync } from "node:fs";
import { parseArgs } from "node:util";
import { json } from "node:stream/consumers";
import { planReads, verifyDelivery } from "./handoff.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { assertConfigCurrent, batchOutputLimit, loadConfig } from "./config.js";
import { IntentdCliClient } from "./rpc.js";
import { createBridgeServer } from "./server.js";
import { HandoffBridgeService } from "./service.js";

function verifyExecutableRegularFile(binPath: string): void {
  const fd = openSync(binPath, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const st = fstatSync(fd);
    if (!st.isFile() || (st.mode & 0o111) === 0) {
      throw Error(`intentdBin is not an executable regular file: ${binPath}`);
    }
  } finally {
    closeSync(fd);
  }
  accessSync(binPath, constants.X_OK);
}

async function main(): Promise<void> {
  if (process.argv[2] === "check-config") {
    if (process.argv.length > 3) {
      throw Error("Usage: intent-bridge check-config");
    }
    const config = loadConfig(process.env);
    verifyExecutableRegularFile(config.intentdBin);
    process.stdout.write(JSON.stringify({
      ok: true,
      intentdBin: config.intentdBin,
      leaseDir: config.leaseDir,
    }) + "\n");
    return;
  }
  if (process.argv[2] === "plan-reads") {
    try {
      const batches = planReads(await json(process.stdin), batchOutputLimit(process.env));
      process.stdout.write(JSON.stringify({ batches }) + "\n");
    } catch {
      process.stderr.write("Cannot plan complete reads. Check IDs, frozen content and limits; split oversized notes before Send.\n");
      process.exitCode = 2;
    }
    return;
  }
  if (process.argv[2] === "verify-delivery") {
    try {
      const result = verifyDelivery(await json(process.stdin));
      process.stdout.write(JSON.stringify(result) + "\n");
      if (!result.verified) process.exitCode = 1;
    } catch {
      process.stderr.write("Invalid owner evidence; reconcile without replay.\n");
      process.exitCode = 2;
    }
    return;
  }
  const config = loadConfig(process.env);
  const client = new IntentdCliClient(config);
  const service = new HandoffBridgeService(client, config);
  const args = process.argv.slice(2);
  if (args.length) {
    const [command, ...options] = args;
    const { values } = parseArgs({
      args: options,
      options: {
        note: { type: "string" },
        "callers-stopped": { type: "boolean" },
        "daemon-restarted": { type: "boolean" },
        "confirm-legacy-settled": { type: "boolean" },
        "allow-without-report": { type: "boolean" },
      },
    });
    const confirm = values["confirm-legacy-settled"] === true;
    if ((command !== "unlock" && command !== "reconcile") ||
        !values.note || !values["callers-stopped"] ||
        (command === "unlock" && (values["daemon-restarted"] || confirm)) ||
        (values["allow-without-report"] && !confirm) || (confirm && values["daemon-restarted"])) {
      throw Error("Stop all bridge callers, then use: intent-bridge unlock|reconcile --note <id> --callers-stopped [--daemon-restarted | --confirm-legacy-settled [--allow-without-report] (reconcile only)]");
    }
    const result = command === "unlock"
      ? await service.unlockHandoff(values.note)
      : await service.reconcileHandoff(values.note, values["daemon-restarted"] === true,
        confirm ? { allowWithoutReport: values["allow-without-report"] === true } : undefined);
    process.stdout.write(JSON.stringify(result) + "\n");
    return;
  }
  const server = createBridgeServer(service, () => assertConfigCurrent(config));
  const transport = new StdioServerTransport();

  await server.connect(transport);
}

main().catch((err) => {
  const message = err instanceof Error ? err.stack ?? err.message : String(err);
  process.stderr.write(`intent-bridge fatal error: ${message}\n`);
  process.exit(1);
});
