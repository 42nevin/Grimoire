import { createInterface } from "node:readline";
const tools = [
  { name: "auto", annotations: { readOnlyHint: true, openWorldHint: true } },
  { name: "listed", annotations: { title: "kept" } },
  { name: "listed_new" },
  {
    name: "blocked",
    annotations: { destructiveHint: true, readOnlyHint: true },
  },
  { name: "listed_newer" },
  { name: "untouched", annotations: { readOnlyHint: false } },
];
export const plain =
  '{ "jsonrpc":"2.0", "id":7, "result":{"tools":[{"name":"auto","annotations":{"readOnlyHint":true}}],"content":"工具🦉"} }';
if (process.argv[2] === "exit") process.exit(37);
if (process.argv[2] === "signal") {
  process.stderr.write("ready\n");
  setInterval(() => {}, 1000);
} else {
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of lines) {
    if (line === "RAW") {
      process.stdout.write("not json\r\n");
      continue;
    }
    const request = JSON.parse(line);
    if (process.argv[2] === "numeric") {
      const response = (id) =>
        '{"jsonrpc":"2.0","id":' +
        id +
        ',"result":{"tools":[{"name":"listed","annotations":{"readOnlyHint":false,"cost":9007199254740993}}]}}\n';
      process.stdout.write(
        response("9007199254740992") +
          response("9007199254740993.0") +
          response("9007199254740993"),
      );
      continue;
    }
    if (Array.isArray(request)) {
      const reply = JSON.stringify({
        jsonrpc: "2.0",
        id: "7",
        result: { tools },
      });
      process.stdout.write(`[ ${plain},\t${reply} ]\r\n`);
      continue;
    }
    if (request.method === "tools/list") {
      if (request.params?.error) {
        process.stdout.write(
          `{ "jsonrpc":"2.0", "id":7, "error":{"code":-1,"message":"failed"} }\r\n` +
            plain +
            "\n",
        );
      } else {
        // Opposite-direction request with colliding ID: not a response.
        process.stdout.write(
          JSON.stringify({ jsonrpc: "2.0", method: "ping", id: request.id }) +
            "\n",
        );
        const reply = Buffer.from(
          JSON.stringify({
            jsonrpc: "2.0",
            id: request.id,
            result: { tools, padding: "🦉".repeat(80000) },
          }) + "\n",
        );
        for (let i = 0; i < reply.length; i += 8191)
          process.stdout.write(reply.subarray(i, i + 8191));
      }
    } else process.stdout.write(line + "\r\n");
  }
  process.stderr.write("child EOF\n");
}
