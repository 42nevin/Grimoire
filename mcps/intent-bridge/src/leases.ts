import { createHash, randomUUID } from "node:crypto";
import { mkdir, open, readFile, rename, unlink } from "node:fs/promises";
import { join } from "node:path";
import { z } from "zod";

// 'status' describes notification delivery only. Never cache Intent's task status.
const base = z.object({
  claimToken: z.string().uuid(),
  workspaceId: z.string(),
  noteId: z.string(),
  claimedAt: z.string().datetime(),
  leaseExpiresAt: z.string().datetime(),
  claimedRev: z.number().int().nonnegative(),
});
const receipt = z.object({
  ok: z.literal(true),
  noteId: z.string(),
  workspaceId: z.string(),
  agentId: z.string(),
  agentName: z.string().nullable(),
  queuedMessageId: z.string().nullable(),
  turnId: z.string().nullable(),
  position: z.number().nullable(),
});
const schema = z.discriminatedUnion("status", [
  base.extend({ status: z.literal("ready") }),
  base.extend({ status: z.literal("sending") }),
  base.extend({
    status: z.literal("notified"),
    notifiedAt: z.string().datetime(),
    receipt,
  }),
]);
export type Lease = z.infer<typeof schema>;
export class LockBusy extends Error {}
function errno(err: unknown, code: string) {
  return (err as NodeJS.ErrnoException)?.code === code;
}
export class LeaseFile {
  private readonly path: string;
  constructor(
    private dir: string,
    private workspaceId: string,
    private noteId: string,
  ) {
    const key = createHash("sha256")
      .update(JSON.stringify([workspaceId, noteId]))
      .digest("hex");
    this.path = join(dir, key);
  }
  async read(): Promise<Lease | null> {
    try {
      const lease = schema.parse(
        JSON.parse(await readFile(this.path + ".json", "utf8")),
      );
      if (
        lease.noteId !== this.noteId ||
        lease.workspaceId !== this.workspaceId
      )
        throw Error("Claim identity mismatch");
      return lease;
    } catch (e) {
      if (errno(e, "ENOENT")) return null;
      throw e;
    }
  }
  async write(lease: Lease) {
    const tmp = this.path + "." + randomUUID() + ".tmp";
    const fd = await open(tmp, "wx", 0o600);
    try {
      await fd.writeFile(JSON.stringify(lease));
      await fd.sync();
    } finally {
      await fd.close();
    }
    await rename(tmp, this.path + ".json");
  }
  async forget() {
    await unlink(this.path + ".json");
  }
  async locked<T>(action: () => Promise<T>): Promise<T> {
    await mkdir(this.dir, { recursive: true, mode: 0o700 });
    const lock = this.path + ".lock";
    const fd = await open(lock, "wx", 0o600).catch((e) => {
      if (errno(e, "EEXIST"))
        throw new LockBusy("Handoff busy. Retry after the current operation.");
      throw e;
    });
    try {
      await fd.writeFile(
        JSON.stringify({
          pid: process.pid,
          workspaceId: this.workspaceId,
          noteId: this.noteId,
        }),
      );
      return await action();
    } finally {
      await fd.close();
      await unlink(lock);
    }
  }
}
