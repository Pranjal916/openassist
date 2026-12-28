/* Following a run's stream after the first one: from cold, after a drop, a resumed leg, and what a broken send left on the server.
 *  The transport half of `useChatTurn.ts`, which re-exports what other modules import from it. */
import { api, ApiError, follow } from "../lib/api";
import { promptStep } from "./tracesteps";
import type { DecideResult, SentMessage, TraceStep } from "../../contract/wire";
import type { Turn } from "./turntypes";
import { applyFrame, type FrameSink } from "./chatframes";


/** How long to wait between attempts to pick a dropped run back up.
 *
 *  The same shape as the ambient stream's policy in `lib/stream.tsx` — 1s doubling to a 30s
 *  ceiling — because a server that went away is coming back. Capped rather than forever: a
 *  run we cannot rejoin after this long is one the reaper will close and explain in the
 *  transcript, so more retries would only mean a spinner over a decided run. */
const REATTACH_DELAYS_MS = [1_000, 2_000, 4_000, 8_000, 16_000, 30_000, 30_000, 30_000];


/** Follow a run this tab did not start, from cold.
 *
 *  A run outlives its request, but only the tab that LAUNCHED it holds its stream — so a
 *  second tab, or the desktop app reopened an hour later, would show a conversation that
 *  looks finished while its run is still going.
 *
 *  SEPARATE FROM `reattach`, WHICH IS NOT THE SAME EVENT: that is a stream that DROPPED, so
 *  it backs off and says "the connection dropped — reattaching…". Reusing it here would put
 *  a sentence about a lost connection in front of a tab that never had one. What the two
 *  share is `applyFrame` — one reducer, two policies about when to give up. The first
 *  connection is quiet; once it breaks, or ends with no ending (a server going away), this
 *  turn is a bubble that spins for a run nobody is following, and the thread does not
 *  refetch under a running turn, so it rejoins through `reattach`.
 *
 *  Resolves false only when the run could not be rejoined, which is what lets `watch` adopt
 *  it again later.
 *
 *  `addCost` is declined for the reason `reattach` declines it (see `FrameSink`), and this
 *  tab's totals come from the conversation's own fetch.
 */
export async function followRun(
  traceId: string,
  signal: AbortSignal,
  into: Pick<FrameSink, "patch" | "trace" | "addThinking" | "addStream" | "addUse" | "addStep"
      | "addSubagent" | "markGapIf">,
): Promise<boolean> {
  let ended = false;
  const watched = {
    ...into,
    patch: (change: Partial<Turn>) => {
      if (change.state === "done" || change.state === "failed" || change.state === "stopped"
          || change.state === "paused") ended = true;
      into.patch(change);
    },
  };
  try {
    await follow(`/runs/${encodeURIComponent(traceId)}/stream`, (name, payload) => {
      applyFrame(name, payload, { ...watched, addCost: () => {}, rememberTrace: () => {} });
    }, signal);
    if (ended) return true;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return true;
  }
  if (signal.aborted) return true;
  return reattach(traceId, signal, watched);
}


/** Rejoin a run whose stream was cut, and keep rendering it: the same stream from where it
 *  broke (`follow`), not "poll until it finishes".
 *
 *  Deliberately does NOT re-issue the turn. Retrying the POST would start a second run,
 *  spending twice for one question.
 *
 *  Exported for `tests/reattach.test.ts` alone — every other caller reaches this through
 *  `afterStreamBroke`. A dropped-and-rejoined stream is exactly the shape that needs a
 *  direct test: the retry loop, the reset-then-replay rule, and the recovery from a real
 *  backend all have to be exercised without waiting on a live server. */
export async function reattach(
  traceId: string,
  signal: AbortSignal,
  into: Pick<FrameSink, "patch" | "trace" | "addThinking" | "addStream" | "addUse" | "addStep"
      | "addSubagent" | "markGapIf">,
): Promise<boolean> {
  const { patch, trace } = into;
  for (let attempt = 0; attempt < REATTACH_DELAYS_MS.length; attempt += 1) {
    if (signal.aborted) return true;
    patch({ state: "reconnecting", stepsGap: true,
            output: "the connection dropped — the run is still going, reattaching…" });
    await new Promise((resolve) => setTimeout(resolve, REATTACH_DELAYS_MS[attempt]));
    if (signal.aborted) return true;

    // `runbus.follow` REPLAYS FROM ITS OWN FIRST FRAME EVERY TIME (`core/loop/runbus.py`),
    // not a tail this reconnect missed — the whole history the ring still holds, `routed`
    // included. So the rebuild is not "keep appending to what this tab already had", which
    // would double every span the first connection had applied; it is "throw that away and
    // take the replay as the whole answer", the walk a fresh `followRun` subscriber makes.
    // Resetting to the one step no frame ever repeats — the prompt, always `steps[0]` — keeps
    // a second, third, … Nth reattach from compounding the duplication.
    into.addStep((steps) => steps.slice(0, 1));
    let sawAnything = false;
    let gapped = false;
    // THE REBUILD, SHADOWED HERE, because this function's own last patch decides the gap
    // and a hole the replay found (`markGapIf` — a decision with no pause to land on) has
    // to survive it. Every step update is a pure function of the array and the rebuild
    // starts from the one step reset above, so the shadow is the array the turn will hold.
    let shadow: TraceStep[] = [promptStep("", 0)];
    const rebuild = {
      ...into,
      addStep: (update: (steps: TraceStep[]) => TraceStep[]) => {
        shadow = update(shadow);
        into.addStep(update);
      },
      markGapIf: (missing: (steps: TraceStep[]) => boolean) => {
        if (missing(shadow)) gapped = true;
        into.markGapIf?.(missing);
      },
    };
    try {
      await follow(`/runs/${encodeURIComponent(traceId)}/stream`, (name, payload) => {
        if (!sawAnything) {
          // THE FIRST FRAME PROVES THE CONNECTION: the turn is running again, and everything the replay
          // refills starts from empty. Left as it stood, the dropped notice stayed glued to the front of
          // the answer, a block the replay re-sends was appended to text already there, and the
          // `resumed` lines, thoughts and token counts the replay re-adds were counted twice (the
          // `resumed` count is how the next leg's replay is told from the legs already drawn).
          patch({ state: "running", output: "", earlier: [], streamBlock: undefined, thinking: [], thinkBlock: undefined, said: [], steersRead: [],
                  trace: [], tokensIn: 0, tokensOut: 0, cacheRead: 0, waitingFor: undefined, busyWith: undefined });
        }
        sawAnything = true;
        if (name === "lost") gapped = true;
        // The SAME reducer the live handler uses, `addStep` included: this replay IS the
        // rebuild, not a second append on top of one. Pricing is declined (see `FrameSink`):
        // this money was already counted once, by the connection that dropped.
        applyFrame(name, payload, { ...rebuild, addCost: () => {}, rememberTrace: () => {} });
      }, signal);
      // A GAPPED REPLAY: a `lost` frame (the ring rolled past what this replay could see) or a
      // `markGapIf` hit (a decision with no pause to land on) means `steps` was rebuilt from a
      // SURVIVING TAIL, and showing it as complete would be a trace that quietly lies about
      // what ran. Left set, `stepsGap` tells `Timeline.tsx` to keep its "may be missing steps"
      // note and TimelineBody to ask `/trace` instead of trusting this rebuild. Cleared when
      // the replay proves it saw everything.
      patch({ stepsGap: gapped });
      return true;                   // the stream ended normally: the run is accounted for
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return true;
      if (sawAnything) {
        // It reconnected and then dropped again mid-replay. Worth another attempt, but say
        // so rather than looking identical to a first failure.
        trace({ label: "reconnected, then dropped again", detail: `attempt ${attempt + 1}` });
      }
    }
  }
  patch({ state: "failed",
          output: "The connection dropped and this turn could not be rejoined. It may still have finished: "
                + "open the conversation again to see." });
  return false;
}

/** What the server says became of the message this tab sent with `clientMsgId` (`GET /sessions/{id}/sent/{client_msg_id}`), or undefined when it
 *  did not take it, or could not be asked. BY THE ID ALONE: the same words sent twice are two ids, so an earlier "yes" never answers for a later one. */
async function sentBy(session: string, clientMsgId: string): Promise<SentMessage | undefined> {
  try {
    return await api<SentMessage>(`/sessions/${encodeURIComponent(session)}/sent/${encodeURIComponent(clientMsgId)}`);
  } catch {
    return undefined;
  }
}

/** A run going (not parked on a card) that THIS message started, else undefined: a steer into another tab's run is not this send's run. */
function goingRunOf(sent: SentMessage | undefined): string | undefined {
  return sent?.started && sent.live && sent.live !== "paused" ? sent.trace_id : undefined;
}

/** THE RUN THE DOOR STARTED FOR A POST THAT NEVER ANSWERED, if there is one. The door launches a chat turn
 *  before it answers the request, so a POST that timed out before `accepted` may have a run going; calling
 *  that turn failed puts a Retry under a question that is being answered, and a retry spends twice.
 *
 *  THE CONVERSATION'S LIVE RUN IS NOT NECESSARILY THIS ONE: it may be a run another tab started, or one this
 *  tab already follows (`taken`), and joining it would draw one run twice and put another question's answer under
 *  this one. So it is this POST's only when the server says this POST's own id started it (`sentBy`). */
export async function startedRun(session: string, clientMsgId: string,
                          taken: (traceId: string) => boolean): Promise<{ trace: string; messageId?: number } | undefined> {
  const sent = await sentBy(session, clientMsgId);
  const run = goingRunOf(sent);
  /* AND ITS QUESTION'S ROW: a turn followed without it is matched to the thread by its words (`merge.ts`), which another tab's same words fool. */
  return run && !taken(run) ? { trace: run, ...(sent?.message_id != null ? { messageId: sent.message_id } : {}) } : undefined;
}

/** How long a stop before the run named itself waits before asking the server what it holds: the POST it cut may still be
 *  on its way in. */
export const STOPPED_EARLY_SETTLE_MS = 300;

/** Whether the server took the message this tab sent with `clientMsgId`, its thread row, and the run it started for it if that run is still
 *  going. A read that fails, or a message the server does not hold by that id, is "not held": the words then go back to the box, where a
 *  second send is the owner's choice. */
export async function heldByServer(session: string, clientMsgId: string):
    Promise<{ stored: boolean; trace?: string; messageId?: number }> {
  await new Promise((done) => setTimeout(done, STOPPED_EARLY_SETTLE_MS));
  const sent = await sentBy(session, clientMsgId);
  if (!sent) return { stored: false };
  return { stored: true, trace: goingRunOf(sent), ...(sent.message_id != null ? { messageId: sent.message_id } : {}) };
}

/** What ends a stream that was not told to: `send()`'s own catch and a resumed leg's
 *  (`followResumedLeg`, below) share this rather than each guessing separately. Three
 *  shapes, and only the middle one does nothing:
 *
 *  - the browser aborted it on purpose (`stop()`) — say so, once;
 *  - the turn already reached a real ending (`settled`) before the socket threw on its way
 *    down — a late, meaningless error under an answer that already landed;
 *  - anything else is a genuine drop, and the run is on its own thread whether or not this
 *    tab can currently hear it — so it reattaches, through the one function that already
 *    knows how, rather than settling a queue on a run that has not settled.
 *
 *  `traceId` is absent only for `send()`'s own failure before the run was even named —
 *  `resume()` always has one, since it is the id a card's tap carries. */
export async function afterStreamBroke(
  error: unknown, settled: boolean, traceId: string | undefined,
  into: Pick<FrameSink, "patch" | "trace" | "addThinking" | "addStream" | "addUse" | "addStep"
      | "addSubagent" | "markGapIf">,
  signal: AbortSignal,
): Promise<void> {
  if (error instanceof DOMException && error.name === "AbortError") {
    into.patch({ state: "stopped",
                output: "⏹ stopped. The stream was cut at your end; the run's budget and "
                      + "wall-clock caps still bound anything already in flight." });
    return;
  }
  if (settled) return;
  if (traceId) { await reattach(traceId, signal, into); return; }
  // A 4xx is the server refusing the turn in its own sentence (an unlisted model), not an unreachable assistant.
  const refused = error instanceof ApiError && error.status >= 400 && error.status < 500;
  into.patch({ state: "failed",
              output: `${refused ? "" : "The assistant could not be reached.\n\n"}${error instanceof Error ? error.message : String(error)}` });
}

/** Carry a paused turn's second leg (or third, or…) — the same replay `followRun` hands a
 *  cold subscriber, aimed at a turn that already carries this run's earlier leg(s) live.
 *
 *  TWO THINGS `followRun` gets right for `watch()` and wrong for `resume()`, and both are
 *  fixed here rather than there, because a tab that wandered onto somebody else's run is
 *  right to want the whole ring and this caller is not:
 *
 *  1. THE RING REPLAYS FROM THE RUN'S START, every time — routed/span/delta/done included —
 *     so applying every frame handed back would apply this turn's OWN earlier leg(s) a
 *     second time: `applyRouted` would insert a second `memory` step, every span would
 *     double the trace and `addUse`'s running totals, and the "answer" step the pause left
 *     behind would gain a twin instead of being repaired. The boundary a client can trust is
 *     the `resumed` frame itself: this turn already carries exactly as many of them as legs
 *     behind it (`owner.trace`'s own "resumed" lines, which only this function ever adds),
 *     so everything before the NEXT one is a replay of what the turn already shows, and is
 *     walked past. That boundary frame's own effects land for real, repairing the stray
 *     "answer" step the way `chatframes.ts`'s `resumed` branch documents. A run that pauses
 *     twice needs no special case: the count just grows.
 *  2. `followRun`'s catch SWALLOWS every non-abort error, correctly for a tab with nothing at
 *     stake. This caller has: the run this leg belongs to is still going whether or not this
 *     tab can hear it, so a drop reattaches through `afterStreamBroke` rather than letting
 *     the caller's `finally` settle a queue on a run that has not settled.
 *
 * THE STREAM CAN LAND BEFORE THE DECISION DOES. The tap's POST and this GET leave the browser together, and the server
 * reopens the run's topic (`resumed` in the ring) only when the POST is being handled. A stream that gets there first
 * finds the pause still closed, replays it and ends, and nothing in it is the new leg: the leg runs on with nobody
 * following it (no steps, no card for a second pause, the box freed under it). So a stream that ended without the
 * new leg's `resumed` waits for the tap's answer, which comes once the topic is reopened (`resume_taken`), and follows
 * again, once: the ring replays the whole run, and the new leg is in it.
 *
 * Resolves true when the tap was refused as `changed`: the card is back and the run is still paused on it, so the caller does not free the box.
 */
/** The decide route's `409 changed`: nothing was decided and the card is back, so the run is still paused on it. */
export const cardChanged = (error: unknown): boolean => error instanceof ApiError && error.status === 409 && error.code === "changed";

export async function followResumedLeg(
  traceId: string, alreadyResumedLegs: number, signal: AbortSignal,
  into: Pick<FrameSink, "patch" | "trace" | "addThinking" | "addStream" | "addUse" | "addStep"
      | "addSubagent" | "markGapIf">,
  answered?: Promise<DecideResult>,
): Promise<boolean> {
  for (let attempt = 0; ; attempt += 1) {
    let seen = 0;
    let active = false;
    await follow(`/runs/${encodeURIComponent(traceId)}/stream`, (name, payload) => {
      if (name === "resumed") {
        seen += 1;
        if (seen > alreadyResumedLegs) active = true;
      }
      if (!active) return;
      applyFrame(name, payload, { ...into, addCost: () => {}, rememberTrace: () => {} });
    }, signal);
    if (active || attempt > 0 || !answered || signal.aborted) return false;
    // An answer that never came, or one that took no leg up (`resumed: false`: a stale card, a second tap), leaves nothing to follow.
    let changed = false;
    const taken = await answered.then((out) => out.resumed === true, (error: unknown) => { changed = cardChanged(error); return false; });
    if (!taken || signal.aborted) return changed;
  }
}

/** Wait, up to `ms`, for a conversation to stop being busy (a Stop that is about to be followed by a new run). False when it did not. */
export async function _idle(busy: () => boolean, ms = 35_000): Promise<boolean> {
  const until = Date.now() + ms;
  while (busy()) {
    if (Date.now() > until) return false;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  return true;
}
