import { setTimeout as sleep } from "node:timers/promises";

// Opt-in billion-context caller, not a Pi extension. Preview: node --test context.test.mjs
// In a worktree, replace the retry loop with one caller per immutable transcript:
//   const compress = compressForSnapshot(send, { signal });
//   const result = await compress({ start, end });
// send({ start, end }, signal) takes integer offsets and returns a result object.
// Map only confirmed retryable, uncommitted failures to { error: "transient" }.
// Surface other results unchanged; do not retry outside this caller.
// Abort and discard the caller on committed progress, not on a new attempt.
// Create a fresh caller for the new transcript before reusing offsets.
// Undo by restoring the original call site. Retire when native retries are bounded
// and deduplicated across calls for the same snapshot.
export function compressForSnapshot(send, { signal, wait = sleep } = {}) {
  const requests = new Map();

  async function run(span) {
    for (let attempt = 0; ; attempt++) {
      signal?.throwIfAborted();
      const result = await send(span, signal);
      if (result.error !== "transient" || attempt === 2) return result;
      await wait(100 * 2 ** attempt, undefined, { signal });
    }
  }

  return ({ start, end }) => {
    const key = `${start}:${end}`;
    // Publish before dispatch; concurrent and later duplicates share the outcome.
    if (!requests.has(key)) requests.set(key, Promise.resolve().then(() => run({ start, end })));
    return requests.get(key);
  };
}
