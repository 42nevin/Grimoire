import { createHash, randomUUID } from "node:crypto";
import { link, mkdir, open, readFile, rename, unlink } from "node:fs/promises";
import { join } from "node:path";
import { z } from "zod";

const revision = z.number().int().nonnegative().safe();
const sha256 = z.string().regex(/^[0-9a-f]{64}$/);
const reportState = z.discriminatedUnion("state", [
  z.object({ state: z.literal("none") }),
  z.object({ state: z.literal("legacy_unhashed_present") }),
  z.object({ state: z.literal("appending_uncertain"), sha256 }),
  z.object({ state: z.literal("confirmed"), sha256 }),
]);
const finishWarning = z.object({ expectedRev: revision, observedRev: revision.nullable() });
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
const notification = z.discriminatedUnion("status", [
  z.object({ status: z.literal("ready") }),
  z.object({ status: z.literal("sending") }),
  z.object({ status: z.literal("notified"), notifiedAt: z.string().datetime(), receipt }),
]);
const identity = z.object({
  workspaceId: z.string(),
  noteId: z.string(),
});
const legacyAttempt = identity.extend({
  claimToken: z.string().uuid(),
  claimedAt: z.string().datetime(),
  leaseExpiresAt: z.string().datetime(),
  claimedRev: revision,
});
const base = legacyAttempt.extend({
  schemaVersion: z.literal(2),
  attempt: revision.min(1),
  legacyV1: z.literal(true).optional(),
  notification,
  reportState: reportState.default({ state: "none" }),
  confirmedReportHashes: z.array(sha256).max(1).optional(),
});
const active = base.extend({
  phase: z.literal("active"),
  finishPending: z.object({ status: z.enum(["blocked", "complete"]), expectedRev: revision }).optional(),
});
const paused = base.extend({
  phase: z.literal("paused_prerequisite"),
  pausedAt: z.string().datetime(),
  pausedRev: revision,
  pauseReason: z.string().min(1),
});
const finished = base.extend({
  settledRev: revision.nullable().default(null),
  concurrentIntentEditWarning: finishWarning.optional(),
});
const settledBlocked = finished.extend({ phase: z.literal("settled_blocked") });
const settledComplete = finished.extend({ phase: z.literal("settled_complete") });
const confirmed = z.discriminatedUnion("phase", [active, paused, settledBlocked, settledComplete]);
const reservation = identity.extend({
  schemaVersion: z.literal(2),
  candidate: active,
  previous: confirmed.nullable(),
  acknowledged: z.boolean(),
});
const leaseSchema = z.discriminatedUnion("phase", [
  active, paused, settledBlocked, settledComplete,
  reservation.extend({ phase: z.literal("reserving") }),
  reservation.extend({
    phase: z.literal("uncertain_claim"),
    conflictReason: z.enum(["claim_outcome_uncertain", "concurrent_intent_edit_detected"]),
    observedRev: revision.nullable(),
  }),
]);
const legacyVersion = z.object({ schemaVersion: z.literal(1).optional() });

export type FinishWarning = z.infer<typeof finishWarning>;
export type ActiveLease = z.infer<typeof active>;
export type ConfirmedLease = z.infer<typeof confirmed>;
export type Lease = z.infer<typeof leaseSchema>;
export function unresolved(lease: Lease | null): lease is Extract<Lease, {
  phase: "reserving" | "uncertain_claim";
}> {
  return lease?.phase === "reserving" || lease?.phase === "uncertain_claim";
}

export function unresolvedMutation(lease: Lease | null):
  "claim_outcome_uncertain" | "report_outcome_uncertain" | "status_outcome_uncertain" | null {
  if (!lease) return null;
  switch (lease.phase) {
    case "reserving":
    case "uncertain_claim":
      return "claim_outcome_uncertain";
    case "active":
      if (lease.finishPending !== undefined) return "status_outcome_uncertain";
      // Fall through to the append fence shared by confirmed phases.
    case "paused_prerequisite":
    case "settled_blocked":
    case "settled_complete":
      return lease.reportState.state === "appending_uncertain" ? "report_outcome_uncertain" : null;
  }
}

const reportHashes = (attempt: ConfirmedLease): string[] =>
  attempt.reportState.state === "confirmed" ? [attempt.reportState.sha256] : [];

const withReportHashes = <T extends ConfirmedLease>(attempt: T): T => ({
  ...attempt, confirmedReportHashes: reportHashes(attempt),
});

const lockSchema = z.object({
  pid: z.number().int().positive().safe(),
  lockId: z.string().uuid(),
  acquiredAtMs: revision,
}).strict();
export class LockBusy extends Error {}
function errno(err: unknown, code: string) {
  return (err as NodeJS.ErrnoException)?.code === code;
}
async function writeTemp<T>(path: string, data: unknown, publish: (tmp: string) => Promise<T>) {
  const tmp = path + "." + randomUUID() + ".tmp";
  const fd = await open(tmp, "wx", 0o600);
  try {
    try {
      await fd.writeFile(JSON.stringify(data));
      await fd.sync();
    } finally {
      await fd.close();
    }
    return await publish(tmp);
  } finally {
    await unlink(tmp).catch((e: unknown) => {
      if (!errno(e, "ENOENT")) throw e;
    });
  }
}

export class LeaseFile {
  private readonly path: string;
  constructor(
    private readonly dir: string,
    private readonly workspaceId: string,
    private readonly noteId: string,
  ) {
    const key = createHash("sha256")
      .update(JSON.stringify([workspaceId, noteId]))
      .digest("hex");
    this.path = join(dir, key);
  }

  private checkIdentity(record: z.infer<typeof identity>) {
    if (record.noteId !== this.noteId || record.workspaceId !== this.workspaceId) {
      throw Error("Claim identity mismatch");
    }
  }

  async read(): Promise<Lease | null> {
    let raw: unknown;
    try {
      raw = JSON.parse(await readFile(this.path + ".json", "utf8"));
    } catch (e) {
      if (errno(e, "ENOENT")) return null;
      throw e;
    }
    let lease: Lease;
    if (legacyVersion.safeParse(raw).success) {
      lease = {
        ...legacyAttempt.parse(raw),
        schemaVersion: 2, attempt: 1, phase: "active", legacyV1: true,
        notification: notification.parse(raw), reportState: { state: "none" },
      };
    } else {
      lease = leaseSchema.parse(raw);
    }
    this.checkIdentity(lease);
    const attempts = unresolved(lease) ? [lease.candidate, lease.previous] : [lease];
    for (const attempt of attempts) {
      if (!attempt) continue;
      this.checkIdentity(attempt);
      const hashes = reportHashes(attempt);
      const stored = attempt.confirmedReportHashes ?? [];
      if (stored.length !== hashes.length || stored[0] !== hashes[0])
        throw Error("Claim report receipt does not match its staged state.");
      if (attempt.notification.status === "notified") this.checkIdentity(attempt.notification.receipt);
    }
    return lease;
  }

  async write(lease: Lease) {
    const path = this.path + ".json";
    const record = unresolved(lease) ? {
      ...lease,
      candidate: withReportHashes(lease.candidate),
      previous: lease.previous && withReportHashes(lease.previous),
    } : withReportHashes(lease);
    await writeTemp(path, leaseSchema.parse(record), (tmp) => rename(tmp, path));
  }
  async forget() {
    await unlink(this.path + ".json");
    const dir = await open(this.dir, "r");
    try {
      await dir.sync();
    } finally {
      await dir.close();
    }
  }

  async locked<T>(action: () => Promise<T>): Promise<T> {
    await mkdir(this.dir, { recursive: true, mode: 0o700 });
    const lock = this.path + ".lock";
    const owner = { pid: process.pid, lockId: randomUUID(), acquiredAtMs: Date.now() };
    const retryDelaysMs = [15, 30, 60];
    let acquired = false;
    try {
      await writeTemp(lock, owner, async (tmp) => {
        for (let attempt = 0; ; attempt++) {
          try {
            await link(tmp, lock);
            acquired = true;
            return;
          } catch (e) {
            if (!errno(e, "EEXIST")) throw e;
            const baseDelay = retryDelaysMs[attempt];
            if (baseDelay === undefined) {
              throw new LockBusy("Handoff busy. Retry after the current operation.");
            }
            const jitterMs = Math.floor(Math.random() * 8);
            await new Promise((resolve) => setTimeout(resolve, baseDelay + jitterMs));
          }
        }
      });
      return await action();
    } finally {
      if (acquired) await unlink(lock);
    }
  }

  async unlock() {
    const lock = this.path + ".lock";
    const owner = lockSchema.parse(JSON.parse(await readFile(lock, "utf8")));
    try {
      process.kill(owner.pid, 0);
    } catch (e) {
      if (!errno(e, "ESRCH")) throw e;
      // The operator must have stopped every bridge caller before running unlock.
      await unlink(lock);
      return;
    }
    throw new LockBusy("Lock owner is still alive; stop bridge callers before unlock.");
  }
}
