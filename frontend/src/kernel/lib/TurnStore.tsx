/* The turn's state, hoisted above the router so navigating away stops watching a run
 * instead of destroying it.
 *
 * A hook's lifetime is its component's, and a run outlives the screen that started it. If
 * `useChatTurn` held `turns`, `busy` and the in-flight `AbortController` in the component that
 * renders the chat, a route change would unmount it and abort the only connection watching
 * the run: the run would carry on spending server-side with nobody listening, and coming
 * back would show a dead thread. So nothing below aborts on unmount.
 *
 * EVERYTHING BELOW IS KEYED BY CONVERSATION. `busy`, `stopping`, the in-flight controller and
 * the live trace id are per session. With one boolean for the whole app, a second conversation
 * would be told its box is busy about a turn in a conversation it cannot see, while the server
 * runs both; and one controller and one trace id would make a stop cancel the OTHER
 * conversation's run.
 *
 * THERE IS NO QUEUE. A message typed while a run goes is sent at once and the server takes it
 * into that run (`useChatTurn`'s `steer`); the server is the only authority on what a run has
 * taken, so two tabs and a phone agree without this file keeping a list.
 *
 * `PRE_SESSION` is the key a turn uses in the seconds before its conversation exists.
 * `adopt()` moves that state onto the real id the moment the server hands one back.
 */
import { createContext, useCallback, useContext, useMemo, useRef, useState,
         type ReactNode } from "react";

import { api } from "../lib/api";
import { say } from "./said";
import type { Turn } from "../../kernel/lib/turntypes";

export type TurnStore = {
  turns: Turn[];
  setTurns: React.Dispatch<React.SetStateAction<Turn[]>>;
  /** Is this conversation working? Reads the ref, so a caller that asks inside a callback
   *  gets the answer now rather than the answer at its last render. */
  busyIn: (session: string | undefined) => boolean;
  setBusyIn: (session: string | undefined, busy: boolean) => void;
  /** Asked to stop, and not yet ended — per conversation, because two can be stopping. */
  stoppingIn: (session: string | undefined) => boolean;
  /** The conversations with a run in flight. The shell's fallback stop reads this: it is
   *  the only control that has to speak for more than one conversation at a time. */
  running: string[];
  inflight: React.MutableRefObject<Map<string, AbortController>>;
  nextTurn: React.MutableRefObject<number>;
  liveTrace: React.MutableRefObject<Map<string, string>>;
  /** Move everything filed under `from` onto `to`. Called once, when a conversation that
   *  did not exist when the words were typed comes back with an id. */
  adopt: (from: string, to: string) => void;
  /** Was stop pressed before this turn had anything to stop? Consumes the request.
   *
   *  Creating a conversation is a round trip, so for that moment the composer shows a stop
   *  over a turn with no run and no stream behind it. A stop that does nothing at all would
   *  be a dead control, which this codebase treats as worse than a missing one. The request
   *  is remembered instead, and `send` honours it the instant it has a stream to abort. */
  claimPendingStop: (session: string) => boolean;
  /** Stop the run in this conversation, from anywhere. It lives on the store rather than in
   *  `useChatTurn` because the run outlives the screen that started it, so the control that
   *  ends it has to outlive that screen too: a kill switch only reachable from the composer
   *  is one you have to navigate back to. `StopBar` in the shell is the always-on-screen
   *  consumer; the composer calls the same function, and both have to say WHICH run they
   *  mean. */
  stop: (session: string | undefined) => void;
  /** Every run at once, and only the shell's fallback uses it — where the person cannot see
   *  which conversations are working, "stop" has to mean all of them or it means nothing. */
  stopAll: () => void;
  /** Whether a composer is on screen. A composer carries its own stop in the send slot, so
   *  the shell's always-visible pill would be a SECOND control with the same name on the
   *  same screen — two buttons called "stop" to a screen-reader user.
   *
   *  Counted rather than flagged, because two composers can be mounted at once: the ask
   *  sheet opens over whatever screen you are on, including the chat view. A flag would be
   *  cleared by whichever unmounted first and the pill would appear behind an open sheet. */
  composers: number;
  /** Call on mount, and call the returned function on unmount. */
  registerComposer: () => () => void;
};

/** The key a turn uses before its conversation exists.
 *
 *  Deliberately the empty string, which is what `surfaces/chat/Chat.tsx` already normalises a missing
 *  route param to when it filters turns — one spelling of "not yet", shared, rather than two
 *  that agree until they do not. */
export const PRE_SESSION = "";

const keyFor = (session: string | undefined) => session ?? PRE_SESSION;

/** What one conversation is doing. Absent means idle — never store an idle row. */
type Live = { busy: boolean; stopping: boolean };

const IDLE: Live = { busy: false, stopping: false };

/** How long a stop is given to actually land before the stream is abandoned.
 *
 *  A backstop, not the mechanism. Generous on purpose: the local loop honours a cancel at
 *  its next turn boundary, and a boundary can be a whole model call away. Firing early would
 *  be a UI that stops watching and calls that stopping. */
export const STOP_GRACE_MS = 30_000;

const Ctx = createContext<TurnStore | null>(null);

export function TurnProvider({ children }: { children: ReactNode }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const nextTurn = useRef(0);
  const inflight = useRef<Map<string, AbortController>>(new Map());
  const liveTrace = useRef<Map<string, string>>(new Map());
  const graceTimers = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  /** Conversations where stop was pressed before there was anything to stop. */
  const pendingStop = useRef<Set<string>>(new Set());

  /* THE REF IS THE TRUTH AND THE STATE IS THE MIRROR, and the order matters.
     `send` asks "is this conversation busy?" inside a callback that was created on an
     earlier render, and a plain `useState` read there is the value from that render — true
     on screen and false to the code deciding whether a send steers. The ref answers now; the
     state exists so the screen re-renders when it changes. Every writer below sets both, in
     that order. */
  const liveRef = useRef<Record<string, Live>>({});
  const [live, setLive] = useState<Record<string, Live>>({});

  const write = useCallback((key: string, change: Partial<Live>) => {
    const before = liveRef.current[key] ?? IDLE;
    const after = { ...before, ...change };
    const next = { ...liveRef.current };
    if (!after.busy && !after.stopping) delete next[key];
    else next[key] = after;
    liveRef.current = next;
    setLive(next);
  }, []);

  /* One reader, three questions. Written as one lookup rather than three near-identical
     closures because the thing that must not drift is WHICH record answers: three copies of
     `liveRef.current[keyFor(session)] ?? IDLE` is three chances for one of them to key
     differently. */
  const liveFor = useCallback(
    (session: string | undefined) => liveRef.current[keyFor(session)] ?? IDLE, []);
  const busyIn = useCallback(
    (session: string | undefined) => liveFor(session).busy, [liveFor]);
  const stoppingIn = useCallback(
    (session: string | undefined) => liveFor(session).stopping, [liveFor]);

  const clearGrace = useCallback((key: string) => {
    const timer = graceTimers.current.get(key);
    if (timer) { clearTimeout(timer); graceTimers.current.delete(key); }
  }, []);

  const setBusyIn = useCallback((session: string | undefined, busy: boolean) => {
    const key = keyFor(session);
    /* The stop is over when the run is. Cleared HERE rather than inside `stop`, because
       only the stream's end knows when the run actually ended. */
    if (!busy) clearGrace(key);
    write(key, busy ? { busy } : { busy, stopping: false });
  }, [clearGrace, write]);

  const running = useMemo(
    () => Object.entries(live).filter(([, l]) => l.busy).map(([key]) => key), [live]);

  const abandon = useCallback((key: string) => {
    inflight.current.get(key)?.abort();
    inflight.current.delete(key);
    clearGrace(key);
    write(key, { stopping: false });
  }, [clearGrace, write]);

  /* STOPPING IS TWO THINGS. Aborting the fetch closes the stream, which is what makes the
     page stop moving. It does nothing whatever to the run: the server keeps calling tools and
     spending, now with nobody watching, and the composer coming back says the opposite. That
     is a Hide button wearing the label of a Stop button, and it is the failure this codebase
     treats as the worst kind — the indicator saying stopped while the mechanism carries on.

     So for a run that has named itself, `stop` asks the server to cancel and does NOT abort
     at the tap: the abort would end the stream, drop `busy` on the same tick, and have every
     surface say the run is over at the moment we asked rather than at the moment it stopped.
     A stop genuinely stops a run on both lanes, so the stream ENDS ON ITS OWN and `busy`
     drops when the run actually ended. `stopping` is the interval between the two.

     `STOP_GRACE_MS` is the backstop for the case where it does not land — an unreachable
     server, a hostd that never got the signal. Waiting forever would be a different lie, and
     abandoning the stream is at least a state we can describe.

     IT TAKES A CONVERSATION, and that is not cosmetic: `liveTrace` is keyed by conversation,
     so pressing stop in one conversation cancels that conversation's run. A kill switch that
     stops something other than the thing in front of you is worse than no kill switch,
     because it is trusted. */
  /* THE WORDS STAND AT THE PRESS: a running turn of this conversation shows what it had said (`frozen`), and reads Stopped once the server took the cancel.
     A refused cancel takes the stop back, and the words that arrived meanwhile show. */
  const markStop = useCallback((session: string | undefined, stop: Turn["stop"]) => setTurns((prev) => prev.map((t) =>
    (t.session === session && t.state === "running"
      ? { ...t, stop, frozen: !stop ? undefined : t.frozen ?? { output: t.output, earlier: t.earlier } } : t))), []);
  const stop = useCallback((session: string | undefined) => {
    const key = keyFor(session);
    markStop(session, "asked");
    const traceId = liveTrace.current.get(key);
    if (!traceId) {
      if (!inflight.current.has(key)) {
        // Nothing to stop YET: the conversation is still being created, so there is no run
        // and no stream. Remembered rather than dropped — `send` aborts the moment it has
        // something to abort — and `stopping` stays up, because that is what is true.
        pendingStop.current.add(key);
        write(key, { stopping: true });
        return;
      }
      // A stream but no run id: the turn is being started, so there is nothing for the
      // server to stop and closing the stream is the only thing that can be done about it.
      abandon(key);
      return;
    }
    write(key, { stopping: true });
    clearGrace(key);
    graceTimers.current.set(key, setTimeout(() => abandon(key), STOP_GRACE_MS));
    // Never silently: a stop the server refused is a run still spending, and the console is
    // the only place that can be said from here (the turn's own trace panel is closed over
    // state this callback does not hold).
    void api<{ says?: string }>(`/runs/${encodeURIComponent(traceId)}/cancel`, { method: "POST" })
      // A stop the agent cannot hear yet is saved, and the server says what happens: the run goes on showing Stopping until the agent is back, so a toast says why.
      .then((stopped) => { if (stopped?.says) say(stopped.says); else markStop(session, "heard"); })
      .catch((error: unknown) => {
        console.warn("the server did not accept the stop; the run may still be going",
                     error);
        markStop(session, undefined);
        abandon(key);
      });
  }, [abandon, clearGrace, markStop, write]);

  const claimPendingStop = useCallback(
    (session: string) => pendingStop.current.delete(keyFor(session)), []);

  const stopAll = useCallback(() => {
    for (const key of Object.keys(liveRef.current)) {
      if (liveRef.current[key]?.busy) stop(key);
    }
  }, [stop]);

  /* The conversation was created after the words were typed, so everything filed under the
     placeholder key moves onto the real one. */
  const adopt = useCallback((from: string, to: string) => {
    if (from === to) return;
    const controller = inflight.current.get(from);
    if (controller) { inflight.current.set(to, controller); inflight.current.delete(from); }
    const trace = liveTrace.current.get(from);
    if (trace) { liveTrace.current.set(to, trace); liveTrace.current.delete(from); }
    const carried = liveRef.current[from];
    if (carried) {
      const next = { ...liveRef.current };
      delete next[from];
      next[to] = carried;
      liveRef.current = next;
      setLive(next);
    }
    const timer = graceTimers.current.get(from);
    if (timer) { graceTimers.current.set(to, timer); graceTimers.current.delete(from); }
    if (pendingStop.current.delete(from)) pendingStop.current.add(to);
  }, []);

  const [composers, setComposers] = useState(0);
  const registerComposer = useCallback(() => {
    setComposers((n) => n + 1);
    return () => setComposers((n) => Math.max(0, n - 1));
  }, []);

  /* No unmount cleanup here, and its absence is deliberate. This provider only unmounts
     when the whole app does — a tab close or a full reload — and the browser tears the
     connection down for us in both. An abort here would orphan the run one level up. */
  return (
    <Ctx.Provider value={{ turns, setTurns, busyIn, setBusyIn, stoppingIn, running, inflight,
                           nextTurn, liveTrace, adopt, claimPendingStop, stop, stopAll, composers,
                           registerComposer }}>
      {children}
    </Ctx.Provider>
  );
}

/** The store, or a loud failure.
 *
 *  Deliberately NOT falling back to local state when the provider is missing. A fallback
 *  would make a forgotten provider render a chat that works perfectly until the moment
 *  somebody navigates — which is precisely the defect this file exists to remove, restored
 *  as a silent one. */
export function useTurnStore(): TurnStore {
  const store = useContext(Ctx);
  if (!store) {
    throw new Error(
      "useChatTurn was used outside <TurnProvider>. The turn state has to live above the "
      + "router, or leaving a conversation kills the run it is watching.");
  }
  return store;
}
