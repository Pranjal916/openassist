/* THE RUNS THIS TAB SAW SETTLE (a `done` frame, `chatframes.applyFrame`), for the two counts that otherwise wait on a re-read of the server's lists.
 *
 * "RUNNING": the tray's count is the server's run list, read again only after a turn's stream closes, and a run's row is written a moment after its answer
 * (a tail: a memory kept, a title, a summary), so "1 running" stood over a finished answer until a later re-read caught it. A run whose end this tab read is
 * not running to the owner, whatever a read that raced its row says. A mark lasts `ENDED_GRACE_MS`, long enough for the row to settle: a run the list still
 * calls running after that is one the pill shows again, and a resumed leg this tab follows is counted by its own stream (`turnsInFlight`).
 *
 * "NEEDS YOU": a pause files its card before its `done` is sent, so the one number (`lib/needsyou`) is read again at once instead of after the stream's next
 * revision, which drew a card on screen that the count did not hold yet. */

/** How long a run whose end this tab read is left out of "running", whatever the run list says. */
export const ENDED_GRACE_MS = 30_000;
const MAX_KEPT = 200;

const ended = new Map<string, number>();
const watchers = new Set<() => void>();

/** This tab read the end of the run `trace`, or its pause (`paused`: it waits on the owner, so it is not ended). */
export function markRunSettled(trace: string | null | undefined, paused = false): void {
  if (!trace) return;
  if (!paused) {
    ended.delete(trace);
    ended.set(trace, Date.now());
    while (ended.size > MAX_KEPT) ended.delete(ended.keys().next().value as string);
  }
  for (const fn of [...watchers]) fn();
}

/** Did this tab read the end of the run `trace` within the grace? */
export function runEnded(trace: string | null | undefined): boolean {
  const at = trace ? ended.get(trace) : undefined;
  return at !== undefined && Date.now() - at < ENDED_GRACE_MS;
}

/** Told whenever this tab sees a run end or pause. */
export function onRunsSettled(fn: () => void): () => void {
  watchers.add(fn);
  return () => { watchers.delete(fn); };
}
