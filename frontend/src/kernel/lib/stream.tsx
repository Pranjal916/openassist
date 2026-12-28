/* ONE stream drives badges, identity, live refresh and the document title — for the whole
 * BROWSER, not one per tab. See `leader.ts` for why: a never-ending SSE connection per tab
 * saturates Chrome's six-per-origin connection pool. Every tab here still runs this same
 * effect; `becomeLeaderThenRun` is what makes only one of them actually open the socket while
 * the rest listen on a BroadcastChannel for what the leader hears.
 *
 * The leader's connection is `fetch` + `readSSE` rather than `EventSource`: `readSSE` is
 * shared with `stream()` and `follow()`, so one frame parser serves all three, and the
 * leader needs a `Response` to hand its abort signal and its timeout to. `EventSource` gives
 * neither.
 *
 * **The frames carry versions, never payloads.** A stream that pushed data would have to be
 * lossless — drop one frame under backpressure and the tab is silently wrong. A stream that
 * pushes `{"runs": "412:3:9001"}` cannot be wrong that way: a component compares the string
 * to what it last fetched and refetches through its own loader if it differs. A dropped
 * frame costs one refresh, never correctness, which is what makes the server's drop-oldest
 * queue safe — and fan-out over BroadcastChannel too: a follower that misses a broadcast is
 * caught up by the very next one, never left wrong.
 *
 * The strings are opaque. Nothing here may parse one; they exist only to be compared.
 */
import {
  createContext, useContext, useEffect, useMemo, useReducer, useRef, useState,
  type ReactNode,
} from "react";

import { report } from "./clientError";
import { ApiError, onTurnsChanged, readSSE, subscribe,
         turnsInFlight as apiTurnsInFlight, readsMoved } from "./api";
import { becomeLeaderThenRun, openChannel, readSnapshot, writeSnapshot } from "./leader";
import { CONTRACT } from "../../contract/wire";

export type Identity = {
  env?: string;
  version?: string;
  build_hash?: string;
  schema_version?: number;
  /** The wire versions THIS SERVER is running, off `core/api/v1/runs.contract_versions()`.
   *  Compared against the `CONTRACT` this bundle was built against, the same way
   *  `build_hash` below is — a hotfix that bumps a contract number with no bundle rebuild
   *  would otherwise pass `build_hash`'s check clean and corrupt this tab's reading of the
   *  next frame it does not recognise. */
  contract?: { turn: number; trace: number; approval: number };
  /** Why the server's live feed is not working, when it is not (`Watcher.feed_error`): the frames after this
   *  `hello` are the cached world, not news. Null or absent when the feed is working. */
  feed_error?: string | null;
};

export type Counts = Record<string, number>;
export type Revisions = Record<string, string>;

/* THE STATES OF THE CONNECTION. Most of what a screen draws is a state of the DATA and lives
 * in `ui/State.tsx`; these are true of the whole page rather than of one fetch, so they live
 * here, the only place that knows them.
 *
 * `down` MEANS NOTHING IS ARRIVING FROM ANYWHERE. When the server stops answering, `api()`
 * throws and every view renders `<Failed>` with whatever sentence came back — the same box a
 * 500 gets — so without `down` a reader could not tell "OpenAssist is not answering" (wait,
 * or go look at the process) from "this particular thing is broken" (the rest of the machine
 * is fine). On a box that upgrades and restarts itself unattended, the first is the common
 * one.
 *
 * `degraded` does NOT cover it: it means the fallback is running and may well be delivering
 * everything — a follower that lost its leader and opened its own socket is degraded and
 * completely up to date. Telling somebody `down` when you mean `degraded`, or the reverse,
 * is confident wrongness.
 */
export type LinkState = "connecting" | "live" | "degraded" | "down";

/** The connection, and WHY it is in the state it is in. A state with no reason attached tells
 *  a reader something is wrong and gives them nothing to do about it, which over a few weeks
 *  teaches them to stop reading it.
 *
 *  THE TWO CLOCKS ARE SEPARATE BECAUSE THEY ANSWER DIFFERENT QUESTIONS.
 *
 *  `heardAt` is when this tab last heard ANYTHING — its own frame or another tab's
 *  broadcast — and it is what "last heard 2m ago" is computed from. It is null until
 *  something has actually arrived, deliberately: the watchdog's own clock (`lastHeard`) is
 *  seeded at mount so it does not fire instantly, and reusing that value here would make a
 *  tab that has never heard one thing announce "last heard 0s ago", which is a confident
 *  lie about the exact fact the reader is trying to establish.
 *
 *  `changedAt` is when the CURRENT state was entered, and it is what the banner's
 *  grace is measured against. Re-publishing the same state must not move it — see
 *  `applyLink`, which enforces that and names the bug it prevents. */
export type Link = {
  state: LinkState;
  /** Why this is not `live`, in a sentence somebody can act on. Null while live. */
  reason: string | null;
  /** Epoch ms of the last frame this tab received, or null if it never has. */
  heardAt: number | null;
  /** Epoch ms when `state` was entered. */
  changedAt: number;
  /** Epoch ms when this spell of trouble (`degraded` or `down`, in any order) began; null while `live` or `connecting`. Moving between the two does not move it, so the
   *  quiet before anything is drawn (`shownLink`) is measured from the first failure, not from the last change of words. */
  troubleSince?: number | null;
  /** What the link was before this spell of trouble: what is drawn while the trouble is still quiet. */
  calm?: "live" | "connecting";
};

/** TROUBLE IS RETRIED QUIETLY THIS LONG before the banner or the rail's light says so: a dropped stream is reconnected on the 1 s, 2 s, 4 s ladder, so a blip, a server busy for a few
 *  seconds or a page load's handover between tabs draws nothing, and a failure that lasts is said.
 *  Long enough for the ladder's first three tries; a restart of the server (about 17 s) is still said. */
export const QUIET_MS = 8_000;

/** The state to draw now, and when the quiet ends (0 when it is not quiet): the link itself, except during the first `QUIET_MS` of trouble, when it is what the link was before (`calm`).
 *  The banner and the rail's light both draw this, so neither says trouble the other is still keeping quiet. */
export function shownLink(link: Link, now: number): { state: LinkState; until: number } {
  const trouble = link.state === "degraded" || link.state === "down";
  const until = trouble && link.troubleSince != null ? link.troubleSince + QUIET_MS : 0;
  return until > now ? { state: link.calm ?? "connecting", until } : { state: link.state, until: 0 };
}

/** The state every tab starts in. A function rather than a constant because `changedAt`
 *  must be the moment this tab mounted, not the moment the module was evaluated. */
function connecting(): Link {
  return { state: "connecting", reason: null, heardAt: null, changedAt: Date.now() };
}

// FOLLOWER STALENESS. The server pings every 15s (`_PING_EVERY_S` in
// `core/surfaces/live.py`) so an idle connection still proves it is alive. A FOLLOWER only
// changes `link` when a message arrives on the BroadcastChannel, so a leader tab that stops
// producing — frozen by Chrome's background-tab throttling while still holding the Web Lock,
// wedged, or crashed in a way that never runs its `catch` — would leave every other tab
// showing "live" forever. Closing the leader tab hands the lock off cleanly, but a leader
// that is merely STUCK never releases it, and no amount of re-bidding helps. Three pings
// missed — one alone could be a slow tick under load — is the signal a follower acts on.
const STALE_MS = 45_000;

/* HOW MANY CONSECUTIVE FAILED RECONNECTS MEAN "not answering" RATHER THAN "reconnecting".
 *
 * THREE, and the number is the backoff's own arithmetic. The delays in `runLeader` are 1s,
 * 2s, 4s, doubling to a 30s ceiling — so against a server that REFUSES the connection
 * outright, which is what a crashed, killed or restarting OpenAssist looks like from a
 * browser, the third failure lands about three seconds after the first. One failure is a
 * dropped socket and happens on any network hiccup; two is still inside the window an
 * ordinary reconnect closes.
 *
 * A server that ACCEPTS the connection and then never answers is slower: it burns
 * `TIMEOUT_MS` (20s, `lib/api.ts`) on every attempt, so it reaches `down` at roughly 63s,
 * showing `degraded` with the timeout's own sentence from t+20s. The count is still the
 * honest thing to count: what makes a server dead rather than slow is that retrying it keeps
 * not working.
 *
 * NOT HIGHER, AND THIS IS THE TRADE. A build replacement takes about 17s end to end, so a
 * threshold of four or five (about 7s or 15s of refusals) would STILL fire during an
 * ordinary ship while making a genuinely dead server take that long to say so. Being briefly
 * right about a restarting server costs much less than being slow about a dead one: the
 * banner is recoverable, appears without animation, and says when this tab last heard
 * anything, so a reader who knows a ship is running can read it as the ship.
 */
const DOWN_AFTER_FAILURES = 3;

/* A REFUSED STREAM IS NOT AN OUTAGE. The server answers 429 once the client holds
 * `MAX_STREAMS_PER_CLIENT` live streams (`core/surfaces/live.py`) — in practice this
 * browser's own tabs — while every other call on the page keeps succeeding. The sentence
 * names the fix, not the status: a reader can act on "close one", and on nothing in
 * "stream 429". */
const TOO_MANY_TABS = "too many open tabs; close one";

/* A SERVER THAT ANSWERS BUT WHOSE FEED HAS STOPPED. Its `hello` says so (`feed_error`), and the frames after it come
 * from a cache, so this tab reads degraded on them and goes live only on the first `ping`, which only a good poll
 * sends. It also keeps its backoff and failure count: it has not heard a working feed yet, and the idle timeout that
 * follows a silent one counts toward `down` like any other failed connection. */
const FEED_FAILING = "the server's live feed is failing; changes may not show";
/** Is `down` (or `degraded`) because of that feed, with the server answering every reconnect, rather than because nothing answers? */
export const feedFailing = (reason: string | null): boolean => reason?.startsWith(FEED_FAILING) ?? false;

/* THE RETRY CEILING, named because the refusal path jumps straight to it. A cap that only
 * a closed tab releases is not cleared by reconnecting faster, so a refused reconnect
 * waits the full backoff instead of hammering 1s/2s/4s at a server that already said no. */
const BACKOFF_MAX_MS = 30_000;

/* THE FIRST 2 s DRAW NOTHING. The design asks for no spinner in the first 400ms at the least —
 * and the stream normally connects in far less than that, so a banner without a grace would
 * flash "Connecting to OpenAssist" at the reader on every page load. A status line that has
 * already gone by the time you have finished reading it is worse than no status line: it
 * trains people to ignore the one place the surface says what the connection is doing.
 *
 * MEASURED HERE, NOT IN THE BANNER, so the banner stays a function of what it is given: it
 * reads `changedAt` and decides at RENDER time, and the one-shot timeout in the effect below
 * exists purely to guarantee it gets a render at the moment the grace expires rather than
 * whenever something else happens to re-render it. */
export const GRACE_MS = 2_000;

type StreamValue = {
  identity: Identity | null;
  counts: Counts;
  revisions: Revisions;
  link: Link;
  /** The server this tab is talking to is not the build this tab loaded, and a turn is in
   *  flight so the reload is waiting. See `useBuildChange`. */
  staleBuild: boolean;
};

// Where the elected leader mirrors its current state for a tab that mounts after it. See
// `leader.ts` — one key, one JSON blob, read once on mount and overwritten on every
// frame the leader receives.
const SNAPSHOT_KEY = "openassist:stream-snapshot";

const StreamContext = createContext<StreamValue>({
  identity: null, counts: {}, revisions: {},
  // `changedAt: 0` and not `Date.now()`: this default is only read by a component rendered
  // OUTSIDE the provider, where nothing drives a connection, and a grace period counted from
  // module-evaluation time would be an arbitrary window in which it silently drew nothing.
  link: { state: "connecting", reason: null, heardAt: null, changedAt: 0 },
  staleBuild: false,
});

/* WHAT THIS TAB LOADED, captured once and never updated. Not state and not a ref: it is a
 * fact about the JavaScript currently executing, and the whole comparison below is against
 * a value that must NOT move when the server's does. */
let loadedBuild: string | null = null;

/* A TAB OPEN ACROSS AN UPGRADE RUNS YESTERDAY'S SCREEN CODE AGAINST TODAY'S SERVER, and it
 * crashes the first time the two disagree (`e.reduce is not a function`). The dist filenames
 * are unhashed, so a reconnecting tab keeps its cached bundle and only its data changes
 * shape.
 *
 * The stream's `hello` frame carries the server's `build_hash`; this compares it with the one
 * this tab loaded, and the reload is the fix for the whole class — guarding one call at one
 * boundary treats the symptom and recurs on the next ship.
 *
 * IT WAITS FOR A TURN. Reloading through somebody's half-written answer is a worse bug than
 * the one being fixed, so a tab with a chat turn open says so in one line and reloads when
 * the turn ends. A tab doing nothing reloads at once, which is what makes an upgrade look
 * like a refresh rather than a crash. */
function reloadWhenIdle(setStale: (v: boolean) => void): void {
  if (apiTurnsInFlight() === 0) {
    window.location.reload();
    return;
  }
  setStale(true);
  const stop = onTurnsChanged(() => {
    if (apiTurnsInFlight() === 0) {
      stop();
      window.location.reload();
    }
  });
}

export function StreamProvider({ children }: { children: ReactNode }) {
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [counts, setCounts] = useState<Counts>({});
  const [revisions, setRevisions] = useState<Revisions>({});
  const [link, setLink] = useState<Link>(connecting);
  const [staleBuild, setStaleBuild] = useState(false);

  useEffect(() => {
    // One controller for the component's whole life; the cleanup below aborts it. It bounds
    // the leader's own fetch (`lockSignal`, below, bounds this tab's bid for the Web Lock).
    const controller = new AbortController();
    let stopped = false;
    const channel = openChannel();

    // A mirror of the state this tab shows, kept OUTSIDE React so the leader can persist a
    // snapshot the instant a frame arrives rather than waiting for a render to read it back.
    // Every write goes through `apply`, which a follower also calls when a broadcast arrives.
    let mirror: StreamValue = { identity: null, counts: {}, revisions: {},
                                link: connecting(), staleBuild: false };

    // The staleness clock. Reset in `apply` — called from BOTH the leader's own SSE loop and a
    // follower's `onMessage` — so it means "last time this tab heard ANYTHING from whoever is
    // running the connection", not "last real data". Read by the watchdog below; a plain
    // closure variable, not a ref, because nothing renders on it.
    //
    // SEEDED AT MOUNT, which makes it the wrong number to put on screen: that is right for a
    // watchdog (it must not fire before anything has had a chance to arrive) and a lie for a
    // banner, so `heardAt` beside it starts null and only holds a time something arrived.
    let lastHeard = Date.now();
    let heardAt: number | null = null;

    // THIS TAB'S CONNECT LOOP, while there is one. It guards `runLeader` against running twice IN
    // THIS TAB: the loop starts when the Web Lock grants, but the staleness watchdog can also start
    // it directly, on top of a lock request that is still queued (and may stay queued forever if the
    // holder is the frozen tab). A second call returns the loop already running, which is also what
    // keeps the lock held when it is finally granted to a tab that is streaming already: returning
    // at once would release it to the next tab in the queue, a second leader.
    let running: Promise<void> | null = null;
    // THE WATCHDOG STARTED THAT LOOP, not the lock: this tab took over because the leader went silent.
    // It gives its stream up when a leader is heard again (`onMessage`), so tabs do not drift back to
    // one stream each until the server's cap refuses them.
    let fallback = false;
    let giveUp: AbortController | null = null;

    // `apply` and `applyLink` write `mirror` back to `localStorage` on every call — from the
    // LEADER'S real frames and from a FOLLOWER'S broadcasts alike, which is harmless
    // duplication and means a follower promoted mid-session already has a fresh snapshot.
    function apply(event: string, data: unknown) {
      lastHeard = Date.now();
      heardAt = lastHeard;
      if (event === "hello") {
        const seen = (data as Identity)?.build_hash || null;
        if (seen && loadedBuild === null) {
          loadedBuild = seen;                       // the build this tab is running against
        } else if (seen && seen !== loadedBuild) {
          reloadWhenIdle(setStaleBuild);
        }
        // THE SAME RELOAD, for a mismatch `build_hash` cannot see: a contract number bumped
        // without a bundle rebuild. `CONTRACT` is this bundle's own, known at compile time,
        // so there is nothing to remember across frames the way `loadedBuild` has to be.
        const contract = (data as Identity)?.contract;
        if (contract && (contract.turn !== CONTRACT.turn || contract.trace !== CONTRACT.trace
            || contract.approval !== CONTRACT.approval)) {
          reloadWhenIdle(setStaleBuild);
        }
        mirror = { ...mirror, identity: data as Identity };
        setIdentity(data as Identity);
      } else if (event === "counts") {
        mirror = { ...mirror, counts: data as Counts };
        setCounts(data as Counts);
      // `.v`, not the frame. The server sends `{v: {runs: "412:3:9001", …}, ts: …}`:
      // spreading the ENVELOPE would leave `revisions` holding `{v, ts}`, every
      // `useRevision(kind)` would look up a key that is not there, and the string would
      // never change. Nothing in this surface would refetch on a stream event: every view
      // mount-only, the live badge saying "live", and the data silently ageing.
      } else if (event === "rev") {
        const next = (data as { v?: Revisions })?.v;
        if (!next) return;
        mirror = { ...mirror, revisions: { ...mirror.revisions, ...next } };
        readsMoved();
        setRevisions((prev) => ({ ...prev, ...next }));
      } else {
        return; // `activity`/`ping`: for whoever cares, and no snapshot to persist
      }
      writeSnapshot(SNAPSHOT_KEY, mirror);
    }

    function applyLink(state: LinkState, reason: string | null) {
      // NOT a `lastHeard` reset, on purpose — unlike `apply`, this can be called BY the
      // watchdog below on itself ("degraded", we are stale"), and resetting the clock
      // there would silence the very check that just fired for another full `STALE_MS`
      // if the fallback connection then fails to establish too.
      //
      // `changedAt` MOVES ONLY WHEN THE STATE MOVES, and the bug otherwise is silent: this
      // file re-publishes the SAME state on purpose and often — the grace timeout so the
      // banner gets a render when the grace ends, the watchdog every 5s so "last heard 2m ago" is not
      // frozen. If those moved `changedAt`, each would push the grace deadline out by another
      // grace and the connecting banner would never draw AT ALL.
      const previous = mirror.link;
      const trouble = state === "degraded" || state === "down";
      const wasTrouble = previous.state === "degraded" || previous.state === "down";
      const next: Link = {
        state, reason, heardAt,
        changedAt: state === previous.state ? previous.changedAt : Date.now(),
        troubleSince: !trouble ? null : wasTrouble && previous.troubleSince != null ? previous.troubleSince : Date.now(),
        calm: !trouble ? undefined : wasTrouble ? previous.calm : previous.state === "live" ? "live" : "connecting",
      };
      mirror = { ...mirror, link: next };
      setLink(next);
      writeSnapshot(SNAPSHOT_KEY, mirror);
    }

    // Seed from whatever the last leader wrote, so a tab that mounts after one already exists
    // does not sit on "connecting" for a full round trip. Applied before the channel listener
    // attaches, so an immediate broadcast still wins if it is newer.
    //
    // A SNAPSHOT OUTLIVES THE BUILD THAT WROTE IT: `localStorage` is keyed by origin, not by
    // bundle, so a tab can read one written minutes earlier by the build it replaced — the
    // ordinary case when an upgrade replaces the server under open tabs. If its `link` is the
    // bare STRING "live" rather than a `Link` object, nothing would throw: `link.state` would
    // be `undefined`, the rail would announce "live updates: undefined" and the banner would
    // branch on a state that does not exist. A silent wrong render is worse than a crash, so
    // the seed's `link` is CHECKED, and one this build cannot read falls back to `connecting`.
    // The rest of the seed is used as written: a shape change to `identity`, `counts` or
    // `revisions` needs its own check here.
    //
    // ONLY A LIVE SEED IS ADOPTED. A tab that has not tried its own connection knows nothing of trouble, and a snapshot's `degraded` is another tab's, often a page's last
    // moment before it was left: adopted, it drew "This tab stopped updating · network error" on the next page at once, with the quiet already spent by an old clock.
    const seed = readSnapshot<StreamValue>(SNAPSHOT_KEY);
    if (seed) {
      const stored = seed.link as Link | LinkState | undefined;
      const usable = typeof stored === "object" && stored !== null
        && stored.state === "live";
      mirror = { ...seed, link: usable ? stored : mirror.link };
      setIdentity(seed.identity);
      setCounts(seed.counts);
      setRevisions(seed.revisions);
      setLink(mirror.link);
    }

    // THE FOLLOWER PATH. Every tab listens, whether or not it turns out to be leader —
    // cheap, and never wrong to run: BroadcastChannel does not deliver a message back to the
    // sender's own instance, so the leader never double-applies its own frames.
    // THE WIRE CARRIES THE STATE AND THE SENTENCE, NEVER THE TWO CLOCKS. `heardAt` and
    // `changedAt` are facts about THIS tab, and a follower that adopted the leader's copies
    // would tell its reader "last heard 0s ago" using a clock belonging to a tab three
    // windows over while its own screen had been frozen for a minute. Each tab computes its
    // own; only the classification and the reason are shared (send what cannot be recomputed,
    // nothing else).
    function onMessage(event: MessageEvent) {
      const msg = event.data as
        | { kind: "frame"; event: string; data: unknown; leader?: boolean }
        | { kind: "link"; link: LinkState; reason?: string | null; leader?: boolean }
        | undefined;
      if (!msg) return;
      // A LEADER IS BACK. Only the lock holder's broadcasts say so: another fallback tab's would have
      // every fallback give up at once and fall back again 45 s later.
      if (fallback && msg.leader) giveUp?.abort();
      if (msg.kind === "link") applyLink(msg.link, msg.reason ?? null);
      else if (msg.kind === "frame") apply(msg.event, msg.data);
    }
    channel?.addEventListener("message", onMessage);

    // THE LEADER PATH. Every tab bids for the lock (`becomeLeaderThenRun`); exactly one
    // runs this. Every frame this tab RECEIVES over its own socket is also broadcast and
    // snapshotted for whichever tabs are not holding it.
    function runLeader(): Promise<void> {
      if (running) { fallback = false; return running; }
      running = connectLoop().finally(() => { running = null; fallback = false; });
      return running;
    }

    async function connectLoop() {
      const own = giveUp = new AbortController();
      const signal = AbortSignal.any([controller.signal, own.signal]);
      let backoff = 1000;
      // CONSECUTIVE failures, zeroed by a connection that actually opens: the count
      // `DOWN_AFTER_FAILURES` is measured against. A stream that opens, delivers for an hour
      // and then drops is one failure, not the hundredth.
      let failures = 0;
      // WHERE THE LADDER STANDS, and the sentence for it: `degraded` until `DOWN_AFTER_FAILURES` in a row, `down`
      // after, and the count rides along for `down` only, where it is the evidence for the claim.
      const standing = (why: string): { state: LinkState; reason: string } => (failures >= DOWN_AFTER_FAILURES
        ? { state: "down", reason: `${why} · ${failures} reconnects have failed` } : { state: "degraded", reason: why });
      while (!stopped && !own.signal.aborted) {
        // WHY WE ARE ABOUT TO BE OFF THE AIR, in a sentence, set on BOTH ways out of the
        // `try`: the catch, and a CLEAN end — `readSSE` returning because the server closed
        // the stream, which is exactly what a restart looks like from here. Without it the
        // single most likely degradation on this box would be the one with the least to say
        // for itself.
        let why: string;
        let feedFailing = false;
        try {
          const response = await subscribe(signal);
          let heard = false;
          await readSSE(response, (event, data) => {
            // LIVE AND THE LADDER RESET ON THE FIRST FRAME, NOT ON THE HEADERS: a server that accepts
            // and then fails before saying anything is not live, and would otherwise be retried every
            // second for ever, each time reading "live" for an instant, and never reach `down`. The
            // exception is a `hello` that says the feed is failing: see `FEED_FAILING`.
            if (!heard) {
              if (event === "hello" && (data as Identity | null)?.feed_error) {
                feedFailing = true;
                const { state, reason } = standing(FEED_FAILING);
                applyLink(state, reason);
                channel?.postMessage({ kind: "link", link: state, reason, leader: !fallback });
              } else if (!feedFailing || event === "ping") {
                heard = true;
                feedFailing = false;
                backoff = 1000;
                failures = 0;
                applyLink("live", null);
                channel?.postMessage({ kind: "link", link: "live", reason: null, leader: !fallback });
              }
            }
            apply(event, data);
            channel?.postMessage({ kind: "frame", event, data, leader: !fallback });
          });
          why = "the server closed the live stream";
        } catch (error) {
          if (controller.signal.aborted || stopped || own.signal.aborted) return;
          if (error instanceof ApiError && error.status === 429) {
            /* THE SERVER ANSWERED WITH "NO". Counting a refusal toward `down` would put
               "OpenAssist is not answering" on a screen the server demonstrably IS
               answering, so the outage count resets instead of growing — and the retry
               waits out the ceiling: hammering a cap that only a closed tab releases is
               how a refused connection turns into a reconnect storm of its own. */
            failures = 0;
            backoff = BACKOFF_MAX_MS;
            why = TOO_MANY_TABS;
          } else {
            why = feedFailing ? FEED_FAILING : error instanceof Error ? error.message : String(error);
          }
          /* REPORTED, not just warned: the live stream dropping is the single most likely
             client failure on this box, and a console line never reaches the server, which is
             the whole reason core/db/schema/025_client_errors.sql exists. The beacon dedupes
             by fingerprint and caps at MAX_PER_PAGE, so a reconnect loop reports once.

             Only the CATCH reports, not the clean-close path above it: a server closing its
             own stream is a normal event (every restart does it), and a `client_errors` row
             for each would bury the rows that mean something. The screen still gets that
             reason; the beacon is for failures nobody was expecting. */
          report({ kind: "stream", where: "stream.tsx", message: why });
        }
        if (stopped || own.signal.aborted) return;
        failures += 1;
        // The fallback has to say it is a fallback: a silent reconnect loop looks identical to
        // a working stream right up until it isn't, and past `DOWN_AFTER_FAILURES` it is a
        // machine that is not answering — a different sentence to say to somebody (`standing`).
        const { state, reason } = standing(why);
        applyLink(state, reason);
        channel?.postMessage({ kind: "link", link: state, reason, leader: !fallback });
        await new Promise((r) => setTimeout(r, backoff));
        backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
      }
    }

    const lockSignal = new AbortController();
    becomeLeaderThenRun(runLeader, lockSignal.signal);

    // THE WATCHDOG. Runs in every tab — a no-op for the leader, which hears its own `apply()`
    // at least once per server ping and so never goes stale. For a FOLLOWER it is the only
    // thing that can notice a leader that has gone silent without closing: the Web Lock only
    // changes hands when the holding tab's task ends, and a frozen tab's task never ends.
    // Re-bidding cannot help, so the way out is this tab opening its OWN connection, as in the
    // no-Web-Locks degrade path `leader.ts` has for an old Safari. `runLeader`'s
    // `running` guard makes that safe to call speculatively: if the real lock grant
    // lands moments later too, the second call is a no-op.
    // `window.setInterval`, not the bare global — written this way to stay legible to
    // `no-restricted-globals`, which bans the bare one.
    //
    // `checkStale` ALSO runs on `visibilitychange`: the realistic recovery on a real Chrome,
    // where the intensive-throttling tier (roughly one timer wake per minute after ~5 minutes
    // backgrounded) is documented policy. Headless Chromium reports every page as
    // `visibilityState: "visible"`, so tests here can neither reproduce that tier nor prove it
    // absent; the listener is the cheap hedge.
    //
    // ONE SENTENCE, TWO DESTINATIONS: the message below is computed once and goes both to
    // `report()` and into the tab's own state, so the best explanation anywhere in the system
    // for the most likely failure on this surface is also what the reader sees.
    function checkStale() {
      if (stopped || running) return;
      const idle = Date.now() - lastHeard;
      if (idle < STALE_MS) return;
      const why = `no broadcast from the elected leader for ${Math.round(idle / 1000)}s — `
        + `falling back to a direct connection`;
      applyLink("degraded", why);
      report({ kind: "stream", where: "stream.tsx", message: why });
      fallback = true;
      void runLeader();
    }

    /* THE BANNER'S CLOCK, KEPT HONEST. "last heard 2m ago" is computed at render time from
     * `heardAt`, so it is only as true as the most recent render — and while the connection
     * is down the only thing that re-renders this tree is a reconnect failing, which the
     * backoff spaces out to once every 30s. A banner reading "last heard 12s ago" three
     * minutes after the fact is worse than saying nothing, because it is specific.
     *
     * So the watchdog re-publishes the current state every 5s while it is not `live`. That
     * changes the object's identity and nothing else — `applyLink` holds `changedAt` where it
     * is — so the banner re-renders and recomputes the words, and the grace is
     * untouched. While `live` this returns immediately. */
    function refreshAge() {
      if (stopped || mirror.link.state === "live") return;
      applyLink(mirror.link.state, mirror.link.reason);
    }

    const watchdog = window.setInterval(() => { refreshAge(); checkStale(); }, 5_000);
    function onVisible() {
      if (document.visibilityState === "visible") checkStale();
    }
    document.addEventListener("visibilitychange", onVisible);

    /* A PAGE BEING LEFT SAYS NOTHING. The browser cuts its stream as it goes ("network error"), and the leader's catch would publish that to every other tab and into the
     * snapshot: the next page, or the tab beside it, read "This tab stopped updating" about a page nobody is looking at. `stopped` makes the loop return on the cut instead
     * (no state, no broadcast, no beacon); the lock goes with the page, and the next leader connects. A page the browser kept whole and shows again has no stream, so it reloads. */
    function onLeave() {
      stopped = true;
      controller.abort();
    }
    function onBack(event: PageTransitionEvent) {
      if (event.persisted) window.location.reload();
    }
    window.addEventListener("pagehide", onLeave);
    window.addEventListener("pageshow", onBack);

    /* The grace, as ONE render rather than a timer that keeps ticking (see `GRACE_MS`).
     * If the stream has already connected by then this fires into a state that is no longer
     * `connecting` and does nothing, which is the common case and the point. */
    const grace = window.setTimeout(() => {
      if (!stopped && mirror.link.state === "connecting") {
        applyLink("connecting", mirror.link.reason);
      }
    }, GRACE_MS);

    return () => {
      stopped = true;
      controller.abort();
      lockSignal.abort();
      window.clearInterval(watchdog);
      window.clearTimeout(grace);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("pagehide", onLeave);
      window.removeEventListener("pageshow", onBack);
      channel?.removeEventListener("message", onMessage);
      channel?.close();
    };
  }, []);

  const value = useMemo(
    () => ({ identity, counts, revisions, link, staleBuild }),
    [identity, counts, revisions, link, staleBuild],
  );

  return <StreamContext.Provider value={value}>{children}</StreamContext.Provider>;
}

export function useStream(): StreamValue {
  return useContext(StreamContext);
}

/** The connection and why it is where it is — for the shell's banner and the rail's light.
 *
 *  A named hook rather than `useStream().link` at two call sites, so the two surfaces that
 *  draw this state are provably drawing the same one. */
export function useLink(): Link {
  return useContext(StreamContext).link;
}

/** The link as the banner and the rail's light draw it (`shownLink`): `shown` is the state to draw, which during the first `QUIET_MS` of trouble is what the link was before. One render
 *  when the quiet ends, since nothing else is due to re-render then. */
export function useShownLink(): Link & { shown: LinkState } {
  const link = useLink();
  const [, wake] = useReducer((n: number) => n + 1, 0);
  const { state, until } = shownLink(link, Date.now());
  useEffect(() => {
    const left = until - Date.now();
    if (left <= 0) return;
    const timer = window.setTimeout(wake, left + 1);
    return () => window.clearTimeout(timer);
  }, [until]);
  return { ...link, shown: state };
}

/** True while a reload is owed and a turn is holding it up. One line on screen, no dialog:
 *  the tab is about to reload itself and the reader only needs to not be surprised. */
export function useBuildChange(): boolean {
  return useContext(StreamContext).staleBuild;
}

/** The current version string for one kind of data, for a `useResource` dependency list. A
 *  view refetches when this changes and at no other time — which is how "no polling on a
 *  timer" is achieved rather than merely asserted.
 *
 *  The FIRST value seen for a kind is a baseline, not a change. The server sends every
 *  revision on connect, so without this every view would mount, fetch, receive the opening
 *  frame, see its dependency change from `""` to a version, and immediately fetch the same
 *  data again — two requests to draw one screen, on every view, on every page load.
 *
 *  Held in a ref rather than state: learning the baseline must not itself be a render. */
export function useRevision(kind: string): string {
  const current = useStream().revisions[kind] ?? "";
  const baseline = useRef<string | null>(null);
  if (baseline.current === null && current) baseline.current = current;
  return baseline.current === current ? "" : current;
}

/** The tab title carries the count of things that need the owner (`lib/needsyou`, the one number), so a 3am approval is visible from another app. */
export function useDocumentTitle(waiting = 0, base = "OpenAssist") {
  useEffect(() => {
    document.title = (waiting ? `(${waiting}) ` : "") + base;
  }, [waiting, base]);
}

/** Stamp the instance onto <html> the moment the stream says which one this is. The Python
 *  shell already did it before first paint; this keeps them agreeing if the answer changes. */
export function useEnvStamp() {
  const { identity } = useStream();
  const env = identity?.env;
  useEffect(() => {
    if (env) document.documentElement.dataset.env = env;
  }, [env]);
}

/** The look prefs' (density, motion): an instant dataset swap
 *  — the motion budget is empty and a change must never animate. Null, or the default the
 *  server leaves unstamped, is the absence of the attribute. */
export function applyChrome(key: "density" | "motion", value: string | null) {
  if (value) document.documentElement.dataset[key] = value;
  else delete document.documentElement.dataset[key];
}
