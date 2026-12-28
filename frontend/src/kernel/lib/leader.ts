/* Multi-tab fan-out for the live stream — ONE fetch per browser, not one per tab.
 *
 * WHY ONE FETCH PER BROWSER. A never-ending SSE connection in every tab exhausts
 * Chrome's per-origin connection pool: the server is HTTP/1.1 and Chrome caps
 * in-flight connections per origin, so one tab's stream can hold a slot forever and
 * every other fetch on every tab — including `/api/health` — queues behind it.
 *
 * LEADER ELECTION VIA THE WEB LOCKS API, NOT A HAND-ROLLED HEARTBEAT.
 * `navigator.locks.request(NAME, callback)` queues every tab that asks for the same
 * exclusive lock and grants it to exactly one at a time; the browser itself releases the
 * lock the instant the holding tab closes, crashes, or navigates away. A
 * BroadcastChannel-plus-heartbeat election would have to reinvent exactly that failure
 * detection with a timeout, and every heartbeat scheme has a window where two tabs believe
 * they are leader (the old one has not missed enough beats to be declared dead) or where
 * none does (a slow tick reads as death). A SharedWorker owns the identical problem from
 * the worker side — it still needs something to notice the worker died — while adding a
 * second bundle and a lifecycle Safari has gotten wrong before.
 *
 * FRAMES FAN OUT OVER BroadcastChannel; THE LATEST SNAPSHOT RIDES localStorage. A tab
 * that opens after the leader is already live needs the current state immediately, not
 * on the next server tick — so the leader mirrors identity/counts/revisions/link into one
 * localStorage key on every change, and a follower reads that key once on mount, before
 * it has heard a single broadcast. localStorage, not sessionStorage: it is the one store
 * every tab of this origin shares regardless of when it opened.
 *
 * DEGRADES TO ONE STREAM PER TAB, NEVER TO NO STREAM, on a browser with neither API
 * (Safari below 15.4, roughly — both shipped the same release). `runLeader` is invoked
 * directly and unconditionally in that case: worse for the connection pool than the fix,
 * but never a blank screen.
 */

const LOCK_NAME = "openassist:stream-leader";
const CHANNEL_NAME = "openassist:stream-fanout";

export function locksSupported(): boolean {
  return typeof navigator !== "undefined" && "locks" in navigator;
}

export function channelSupported(): boolean {
  return typeof BroadcastChannel !== "undefined";
}

/** A channel to fan frames out on, or null on a browser that lacks one. Callers treat "no
 *  channel" as "this tab is on its own", which is also the correct behaviour for a browser
 *  that cannot coordinate tabs at all. */
export function openChannel(): BroadcastChannel | null {
  return channelSupported() ? new BroadcastChannel(CHANNEL_NAME) : null;
}

/** Whatever the leader last wrote for `key`, or null — a fresh tab's ONE read of the
 *  world, so it does not sit on "connecting" for a full round trip while a live leader is
 *  already running in another tab. Never throws: a private window, a full quota, or a
 *  disabled store all just mean "nothing to seed from", which is exactly the state a tab
 *  with no leader yet would show anyway. */
export function readSnapshot<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function writeSnapshot<T>(key: string, value: T): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode, quota, or storage disabled — the broadcast still reaches every OTHER
       open tab; only a tab opening fresh after this one loses the head start. */
  }
}

/** Try to become the one tab that holds the live connection, and run it for as long as
 *  this tab is the leader.
 *
 *  `runLeader` is expected to run until `signal` aborts — it is `stream.tsx`'s reconnect
 *  loop. Its promise settling releases the lock (per the Web Locks contract), which is
 *  what lets the next queued tab become leader with no polling and no timeout: the browser
 *  notices the holder is gone the moment its task ends, which for a closed tab is
 *  immediate and for THIS tab is `signal` aborting and the loop returning.
 *
 *  On a browser without `navigator.locks`, `runLeader` is called directly — every tab
 *  becomes "leader" of itself, one stream per tab.
 */
export function becomeLeaderThenRun(runLeader: () => Promise<void>, signal: AbortSignal): void {
  if (!locksSupported()) {
    void runLeader();
    return;
  }
  navigator.locks.request(LOCK_NAME, { signal }, runLeader).catch((error: unknown) => {
    // Aborting a QUEUED (not yet granted) request rejects with AbortError — the normal
    // shape of "this tab unmounted before its turn came", not a failure to report.
    if (error instanceof DOMException && error.name === "AbortError") return;
    throw error;
  });
}
