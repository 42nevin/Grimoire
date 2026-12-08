import { isAbsolute } from "node:path";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { assertConfigCurrent, loadConfig } from "../../dist/config.js";
import { IntentdCliClient } from "../../dist/rpc.js";
import { createBridgeServer } from "../../dist/server.js";
import { HandoffBridgeService } from "../../dist/service.js";

const home = process.argv[2];
if (!home || !isAbsolute(home)) throw Error("The live fixture requires its isolated policy home.");
const config = loadConfig(process.env, home);
// Keep the real HOME for intentd's default data directory, not for the test policy.
const service = new HandoffBridgeService(new IntentdCliClient(config), config);
const server = createBridgeServer(service, () => assertConfigCurrent(config, process.env, home));
await server.connect(new StdioServerTransport());
