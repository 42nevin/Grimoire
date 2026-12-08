import { spawn } from "node:child_process";
import { once } from "node:events";
import type { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { Protocol } from "./protocol.js";

function parse(args: string[]) {
  const sep = args.indexOf("--"),
    command = args[sep + 1];
  const usage = () =>
    new Error(
      "Usage: mcp-annotate-stdio [--readonly-tools name,...] [--no-auto-readonly] -- command [args...]",
    );
  if (sep < 0 || !command?.trim()) throw usage();
  const names = new Set<string>();
  let auto = true;
  for (let i = 0; i < sep; i++) {
    if (args[i] === "--no-auto-readonly") auto = false;
    else if (args[i] === "--auto-readonly") auto = true;
    else if (args[i] === "--readonly-tools" && ++i < sep) {
      const items = args[i]!.split(",").map((n) => n.trim());
      if (items.some((n) => !n || n.startsWith("--"))) throw usage();
      items.forEach((n) => names.add(n));
    } else throw usage();
  }
  return {
    protocol: new Protocol(names, auto),
    command,
    args: args.slice(sep + 2),
  };
}

// Split on LF bytes before decoding so UTF-8, CRLF, and a final unterminated
// line survive chunk boundaries. Accumulate fragments once per line.
async function* lines(input: Readable, map: (line: Buffer) => Buffer) {
  let fragments: Buffer[] = [];
  for await (const chunk of input as AsyncIterable<Buffer>) {
    let at = 0,
      lf: number;
    while ((lf = chunk.indexOf(10, at)) >= 0) {
      const part = chunk.subarray(at, lf + 1);
      yield map(fragments.length ? Buffer.concat([...fragments, part]) : part);
      fragments = [];
      at = lf + 1;
    }
    if (at < chunk.length) fragments.push(chunk.subarray(at));
  }
  if (fragments.length) yield map(Buffer.concat(fragments));
}
async function main() {
  const opts = parse(process.argv.slice(2));
  const child = spawn(opts.command, opts.args, {
    shell: false,
    stdio: ["pipe", "pipe", "inherit"],
  });
  const signals = ["SIGINT", "SIGTERM"] as const;
  const forward = (signal: NodeJS.Signals) => child.kill(signal);
  for (const s of signals) process.on(s, forward);
  const closed = once(child, "close");
  child.once("exit", () => process.stdin.destroy());
  child.once("error", () => process.stdin.destroy());
  const input = pipeline(
    lines(process.stdin, (b) => opts.protocol.line(b, true)),
    child.stdin,
  ).catch((e) => {
    if (
      !["EPIPE", "ERR_STREAM_PREMATURE_CLOSE", "ABORT_ERR"].includes(e.code)
    ) {
      child.kill();
      throw e;
    }
  });
  const output = pipeline(
    lines(child.stdout, (b) => opts.protocol.line(b, false)),
    process.stdout,
  );
  try {
    const [[code, signal]] = await Promise.all([closed, input, output]);
    if (signal) {
      for (const s of signals) process.removeListener(s, forward);
      process.kill(process.pid, signal);
    } else process.exitCode = code ?? 1;
  } catch (e) {
    child.kill();
    throw e;
  } finally {
    for (const s of signals) process.removeListener(s, forward);
  }
}
main().catch((e) => {
  process.stderr.write(`mcp-annotate-stdio: ${e.message}\n`);
  process.exitCode = 1;
});
