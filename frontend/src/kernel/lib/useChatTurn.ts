/* The turn: everything that happens between pressing send and the run being over.
 *
 * Every host of a conversation uses this exact machinery: a second implementation of
 * send/stop/frame-handling behind another host is how two chat surfaces end up
 * disagreeing about what a `routed` frame means. The contract pins read this file.
 *
 * It is a hook over `TurnStore`: the state is a provider above the router, because a hook's
 * lifetime is its component's and a run outlives the screen that started it.
 */
import { useCallback, useEffect, useRef } from "react";

import { api, ApiError, follow, stream } from "../lib/api";
import { PRE_SESSION, useTurnStore } from "../lib/TurnStore";

import { applyDenied, promptStep } from "./tracesteps";

import { PLAN_REJECTED, type PermissionMode, type DecideResult, type SteeredFrame } from "../../contract/wire";
import type { Steer, Turn } from "./turntypes";

/* This hook is the TRANSPORT: opening a stream, losing it, backing off, finding it again,
   and owning the state the reducer writes into. What a frame MEANS is `chatframes.ts`;
   what a span looks like once written down is `traceshape.ts`. */
import { applyFrame } from "./chatframes";
import { turnSink, turnSinkByTrace } from "./turnsink";
import { afterStreamBroke, cardChanged, followResumedLeg, followRun, heldByServer, startedRun, _idle } from "./runfollow";

/* Every import path other modules use stays this file: the sink and the run-following transport live in siblings. */
export { turnSink } from "./turnsink";
export { followRun, reattach, STOPPED_EARLY_SETTLE_MS } from "./runfollow";


/** A message's own id (`client_msg_id`), made here, once per message: the server knows a retry by it, and a tab asks what became of a send by it. */
export function newClientMsgId(): string {
  return `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
}

export type ChatTurn = {
  turns: Turn[];
  busy: boolean;
  /** Send `text` in `session`. `startSession` is called when there is no session yet, so the
   *  host decides how a conversation comes into existence (the view navigates; the panel
   *  does not). Returns when the stream is finished, one way or another.
   *
   *  A SEND WHILE A RUN GOES IS A STEER, not a queue: the words go to the server at once and
   *  the run reads them at its next step (`steer` below), drawn in the running turn as an
   *  ordinary bubble with the line that is true of it. Nothing waits in this tab. The one
   *  case that is not sent is the one that cannot be: the conversation has no run to take it
   *  yet, or the run is not answering (its stream dropped), and `"kept"` says the words were
   *  NOT sent, so the host leaves them in the box; `"unsent"` is a Stop that landed before the server took the message, whose words go back
   *  in the box too, and the host says so. `{ refused }` is the door's 422 for a message with images (a model that takes none): nothing was
   *  written, so the bubble goes and the host puts the words and the images back with the door's sentence. Interrupting is `stop()`: with a message
   *  waiting the server starts the next run with it, and this tab follows (`continues`). */
  send: (text: string, session: string | undefined,
         startSession: () => Promise<string | null>,
         /** `spoken` marks a turn that will be read aloud, so the server can cap the
          *  answer at two sentences. `replaces` is the id of a message this one supersedes
          *  — an edit or a regenerate. Both optional, so edit rides the one send path
          *  rather than becoming a second. */
         opts?: { spoken?: boolean; replaces?: number;
                  planApproved?: boolean; without?: string; clientMsgId?: string; images?: (string | number)[] })
         => Promise<void | "kept" | "unsent" | { refused: string }>;
  /** Adopt a run this tab did not start, and follow it to the end.
   *
   *  Idempotent per trace: called from an effect that re-runs whenever the conversation
   *  refetches, and a second subscription to one run would render its frames twice. */
  watch: (traceId: string, prompt: string) => void;
  /** Carry a PAUSED turn to its second leg, in place. `traceId` is the run's — the
   *  only id an `ApprovalCard` tap ever has — and this finds the turn that is parked on it
   *  and keeps writing into that SAME object rather than starting another.
   *
   *  `follow=false` is the deny path: a denied approval ends the run inside the SAME decide
   *  request (`close_denied_run`, `core/security/approvals.py`), so there is no second leg
   *  to open a stream for — this just lets go of the box the pause was holding, and folds
   *  the decide route's own answer (`answered`) onto the pause it closed.
   *
   *  Idempotent per trace, the same reason `watch` is: `onDecided` fires at tap time and a
   *  slow network could in principle call this twice for one card before the first attempt
   *  settles. */
  resume: (traceId: string, follow?: boolean, answered?: Promise<DecideResult>) => void;
  stop: () => void;
  /** Reject a held plan: cancels the parked run, saying why, so the server stores "Plan rejected.
   *  Nothing ran." where a stop would leave its own sentence; the turn shows it meanwhile.
   *  Resolves true once the cancel landed. `revivedTrace` names a held plan that is not a
   *  local turn (revived after a reload). */
  rejectPlan: (revivedTrace?: string) => Promise<boolean>;
  /** Clear busy for `session`, for a local `paused` turn whose own settle is never going to
   *  fire because a decision made elsewhere — another tab, the CLI, a reload — is what
   *  actually ended it. `Chat.tsx` calls this the moment the thread's own refetch shows a
   *  served row that superseded a local turn still marked `paused`, so the composer does not
   *  stay stuck asking for a decision that has already been made. */
  settleBusy: (session: string) => void;
  /** Take back a message sent to a running turn before the run reads it. True when the server withdrew it; false when the run had already read it, which the
   *  bubble then says. */
  withdraw: (session: string, messageId: number) => Promise<boolean>;
  /** Asked to stop, and not ended yet — THIS conversation's honest middle state.
   *
   *  A stop is not instant on the local lane and cannot be: the loop honours it at its next
   *  boundary, and a boundary can be a whole model call away, because killing a call in
   *  flight throws away the spans for money already spent. So the surface has to say what it
   *  is waiting for: a composer that comes back free while the box is still working would
   *  be a lie. */
  stopping: boolean;
};



export function useChatTurn(model: string, session?: string, mode?: PermissionMode): ChatTurn {
  /* `model` is an argument because it is a property of the HOST doing the sending, not of the run in flight.

     `session` is the conversation THIS host is showing, and it is what `busy` and
     `stop` are about, so a second conversation is never told to wait for a turn it cannot
     see and stopping one run never cancels another. A host that has not created its
     conversation yet passes nothing, and `PRE_SESSION` carries it until `adopt` moves it. */
  const { turns, setTurns, busyIn, setBusyIn, stoppingIn, inflight, nextTurn, liveTrace,
          adopt, claimPendingStop, stop } = useTurnStore();

  /* THE HOST'S MODE, and the turns as they stand, read at the moment a send goes out. Refs
     rather than dependencies: a send must go out under the mode the owner has NOW, and see the
     turns as they are NOW, not as they were at the render that made this callback
     (`core/loop/mode.py`: a mode named on a turn is the conversation's from then on). */
  const modeRef = useRef(mode);
  const turnsRef = useRef(turns);
  /** Traces this tab has already picked up, so the effect that calls `watch` can re-run —
   *  and it does, on every refetch of the conversation — without subscribing twice. A ref
   *  and not state: subscribing is not a render, and making it one would re-run the effect
   *  that caused it. */
  const watching = useRef<Set<string>>(new Set());
  useEffect(() => { modeRef.current = mode; turnsRef.current = turns; });

  /* `stop` lives on the store (TurnStore.tsx) so the shell's always-visible kill switch can
     call it. NO ABORT ON UNMOUNT, and that is deliberate: aborting the fetch does not stop
     the run, it stops WATCHING it — the run would keep spending server-side and coming back
     would show a dead thread. The store lives above the router, so a route change never
     orphans the stream. */

  /** A MESSAGE SENT WHILE A RUN GOES. It is drawn at once as a bubble in the running turn ("sending"), and the ONE chat route decides what it is: its first frame is
   *  `steered` when the run took it (the bubble becomes "sent", and the run's own stream says when it was read), or `accepted` when the run had just ended and the
   *  server started a new one with it (this tab lets go of that stream and adopts the run from the thread, as it does for a run another tab started). A failure to reach the
   *  server marks the bubble, and the words are still in it for the owner to see.
   *
   *  `"kept"` is the one case that is not sent: no running turn here to hang it on (the conversation is still being made, or the turn is `reconnecting`), or the server
   *  says the run is not answering (`queued` with a reason, nothing written), and the words stay in the box. */
  const steer = useCallback(async (prompt: string, sessionId: string | undefined,
                                    now: Turn[], again?: string): Promise<void | "kept"> => {
    const owner = sessionId ? now.find((t) => t.session === sessionId && t.state === "running") : undefined;
    if (!sessionId || !owner) return "kept";
    /* A MESSAGE SENT AGAIN KEEPS ITS ID AND ITS BUBBLE (`again`): the server may have saved the first try whose answer never came back, and one id is how it knows the second is the same message. */
    const id = again ?? newClientMsgId();
    const onOwner = (change: (steers: Steer[]) => Steer[]) =>
      setTurns((prev) => prev.map((t) => (t.key === owner.key ? { ...t, steers: change(t.steers ?? []) } : t)));
    onOwner((steers) => (steers.some((s) => s.id === id)
      ? steers.map((s) => (s.id === id ? { ...s, state: "sending" as const } : s))
      : [...steers, { id, text: prompt, state: "sending" }]));
    const into = turnSink(setTurns, owner.key);
    const controller = new AbortController();
    let outcome = "failed" as "steered" | "ran" | "failed" | "kept";
    try {
      await stream(`/sessions/${encodeURIComponent(sessionId)}/chat`,
                   { content: prompt, model, client_msg_id: id,
                     ...(modeRef.current ? { mode: modeRef.current } : {}) },
                   (name, payload) => {
                     if (name === "steered") {
                       outcome = "steered";
                       into.steered?.({ ...(payload as SteeredFrame), client_msg_id: id, text: prompt });
                     } else if (name === "accepted") { outcome = "ran"; controller.abort(); }
                     else if (name === "queued") { outcome = "kept"; }               // the run is not answering: nothing was written, the words stay in the box
                   }, controller.signal);
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) outcome = outcome === "steered" ? "steered" : "failed";
    }
    if (outcome === "ran" || outcome === "kept") onOwner((steers) => steers.filter((s) => s.id !== id));
    if (outcome === "kept") return "kept";
    if (outcome === "failed") onOwner((steers) => steers.map((s) => (s.id === id ? { ...s, state: "failed" as const } : s)));
  }, [model, setTurns]);

  /** A run stopped with a message waiting hands over to the run the server started with it: a turn for it, in place, followed from its first frame (the ring replays the
   *  whole run), the box and Stop kept for it. Answers the run that follows THAT one, if it was stopped the same way, and whether it parked on a card. */
  const carryOn = useCallback(async (c: NonNullable<Turn["continues"]>, target: string):
      Promise<{ next?: Turn["continues"]; paused: boolean }> => {
    /* WHAT THE STOPPED TURN HELD UNREAD IS NOW THIS TURN'S QUESTION, all of it in the order sent, in the server's own words (`continues.text`), so its bubbles leave the
       turn they were under and are drawn once, as the question that follows. */
    const prompt = c.text;
    setTurns((prev) => prev.map((t) => (t.continues?.traceId === c.traceId
      ? { ...t, steers: (t.steers ?? []).filter((s) => s.state === "read") } : t)));
    /* THE STOP IS OVER: the run it stopped has ended, and the one that carries on is not being stopped, so the box says Stop again and the stop's grace timer
       (which would abandon this stream) is cleared. */
    setBusyIn(target, false);
    setBusyIn(target, true);
    const key = ++nextTurn.current;
    const raw = turnSink(setTurns, key);
    let settled = false;
    let paused = false;
    let next: Turn["continues"];
    const patch = (change: Partial<Turn>) => {
      if (change.state === "done" || change.state === "failed" || change.state === "stopped" || change.state === "paused") settled = true;
      if (change.state) paused = change.state === "paused";
      if (change.continues) next = change.continues;
      raw.patch(change);
    };
    const into = { ...raw, patch };
    setTurns((prev) => [...prev, {
      key, session: target, prompt, output: "", trace: [], state: "running" as const, approvals: [], spent: 0,
      startedMs: Date.now(), thinking: [], steps: [promptStep(prompt, Date.now())], mode: modeRef.current,
      messageId: c.messageId, traceId: c.traceId,
    }]);
    liveTrace.current.set(target, c.traceId);
    const controller = new AbortController();
    inflight.current.set(target, controller);
    const addCost = (spent: number) =>
      setTurns((prev) => prev.map((t) => (t.key === key ? { ...t, spent: t.spent + spent } : t)));
    try {
      await follow(`/runs/${encodeURIComponent(c.traceId)}/stream`,
                   (name, payload) => applyFrame(name, payload, { ...into, addCost, rememberTrace: () => {} }),
                   controller.signal);
    } catch (error) {
      await afterStreamBroke(error, settled, c.traceId, into, controller.signal);
    }
    return { next, paused };
  }, [inflight, liveTrace, nextTurn, setBusyIn, setTurns]);

  const send = useCallback(async (
    text: string,
    sessionId: string | undefined,
    startSession: () => Promise<string | null>,
    /* SPOKEN RIDES WITH THE ASK: talk mode's turns are the same turns through the same
       pipeline, and the flag only tells the server the answer will be read aloud, so the
       persona can cap it at two sentences. */
    opts: { spoken?: boolean; key?: number; replaces?: number;
            planApproved?: boolean; without?: string; clientMsgId?: string; images?: (string | number)[] } = {},
  ) => {
    const prompt = text.trim();
    if (!prompt) return;
    /* A MESSAGE SENT WHILE A CARD WAITS CLOSES THE CARD, and what it held does not run: the
       server's rule (`supersede_held_runs`), and the composer says so before it happens. The
       paused turn lets go here, and this send runs under the busy flag it raised. A held plan
       is the same thing: Accept and Edit are sends that replace it. */
    const held = sessionId ? turnsRef.current.find(
      (t) => t.session === sessionId && t.state === "paused") : undefined;
    if (held) {
      setTurns((prev) => prev.map((t) => (t.key === held.key
        ? { ...t, state: "stopped" as const, spec: undefined, approvals: [] } : t)));
      liveTrace.current.delete(held.session);
    }
    /* THE KEY EVERYTHING BELOW IS FILED UNDER. `sessionId` is undefined for the first
       message of a conversation that does not exist yet; `PRE_SESSION` holds its place until
       the server hands back an id, and `adopt` moves the whole lot across. Two conversations
       never share a busy flag or a stop. */
    const preKey = sessionId ?? PRE_SESSION;
    if (busyIn(preKey) && !held) {
      /* A RUN IS GOING HERE. Words typed now are a correction or a follow-up, and the server
         takes them into that run (`steer`). An edit, a regenerate, an accepted plan or a
         send-without is a turn of its own: it is a Stop and a new run in one press. */
      if (opts.replaces === undefined && !opts.planApproved && !opts.without) {
        if (opts.images?.length) return "kept";                 // an image never rides a steer: it waits in the box for its own turn
        return steer(prompt, sessionId, turnsRef.current, opts.clientMsgId);
      }
      if (!sessionId) return "kept";
      stop(sessionId);
      if (!await _idle(() => busyIn(preKey))) return "kept";
    }
    /* MARKED BUSY BEFORE THE AWAIT, which guards a race: `startSession()` is a round trip,
       and while it is in flight this conversation would read as idle — so a second send in
       the same window would start a SECOND run instead of queueing. The flag goes up on the
       placeholder key and moves with everything else when the id arrives. */
    setBusyIn(preKey, true);
    const target = sessionId ?? await startSession();
    if (!target) {
      // No bubble to put the failure in, but the flag raised above has to come back down or
      // the composer stays dead.
      setBusyIn(preKey, false);
      return;
    }
    /* The conversation exists now: move the busy flag, the controller and the trace id onto
       its id. */
    adopt(preKey, target);

    const key = ++nextTurn.current;
    /* SETTLED IS WATCHED HERE, NOT RE-DERIVED IN THE CATCH BELOW: `patch` is the one place
       every frame handler and this function set the turn's `state` through, so wrapping it
       is one flag rather than a second copy of `applyFrame`'s "done" logic to keep in sync
       by hand. */
    const rawInto = turnSink(setTurns, key);
    let settled = false;
    /* PAUSED IS TRACKED SEPARATELY FROM SETTLED. Both are true the moment a
       `done{needs_approval|needs_spec}` frame lands — the leg that reached US is over, so a
       late socket error must not call `reattach()` on a run that only looks dropped. But
       `paused` alone decides the `finally` below: the box stays held while the card waits
       for a tap, and `resume()` is what lets it go. `continued` is a run stopped with a
       message waiting: the next run carries on with it, and this tab follows it. */
    let paused = false;
    let continued: Turn["continues"];
    const patch = (change: Partial<Turn>) => {
      if (change.state === "done" || change.state === "failed" || change.state === "stopped"
          || change.state === "paused") {
        settled = true;
      }
      if (change.state) paused = change.state === "paused";
      if (change.continues) continued = change.continues;
      rawInto.patch(change);
    };
    const into = { ...rawInto, patch };
    let unsent = false;
    let refused: string | null = null;
    const addCost = (spent: number) =>
      setTurns((prev) => prev.map((t) => (
        t.key === key ? { ...t, spent: t.spent + spent } : t)));
    const rememberTrace = (id: string) => { liveTrace.current.set(target, id); };

    const startedMs = Date.now();
    /* THE SEND'S OWN ID (`client_msg_id`): what the server took is asked by it, never by the words, so an earlier message with the same words
       never answers for this one, and a retry carrying it is the same message. New for every turn: `opts.clientMsgId` is a steer's
       resend, which `steer()` above keeps. */
    const clientMsgId = newClientMsgId();
    setTurns((prev) => [...prev, {
      key, session: target, prompt, output: "", trace: [], state: "running" as const,
      approvals: [], spent: 0, startedMs, thinking: [],
      steps: [promptStep(prompt, Date.now())], mode: modeRef.current, replacesId: opts.replaces,
      ...(opts.images?.length ? { images: opts.images } : {}),
    }]);
    const controller = new AbortController();
    inflight.current.set(target, controller);
    liveTrace.current.delete(target);
    /* STOP PRESSED WHILE THE CONVERSATION WAS BEING CREATED: the store remembers the press,
       and it is honoured here, at the first moment there is something to abort. The abort
       throws into the catch below, which renders the turn as stopped. */
    if (claimPendingStop(target)) controller.abort();

    /* Agency (SKILL.md): "an in-flight run that cannot be cancelled from the surface showing
       it is a bug, not a missing feature." Everything below is wrapped and `busy` is cleared
       in `finally`, so one dropped connection cannot disable the composer until the page is
       reloaded.

       `stream()` rather than EventSource: a chat turn is a POST, and EventSource only ever
       issues a GET. */
    try {
      await stream(`/sessions/${encodeURIComponent(target)}/chat`,
                   { content: prompt, model, client_msg_id: clientMsgId,
                     ...(opts.spoken ? { source: "talk" } : {}),
                     /* THE MODE RIDES WITH THE TURN: the server runs it under this mode and
                        keeps it as the conversation's. `plan_approved` is only ever the plan
                        card's Approve, which sends the approved words as they are. */
                     ...(modeRef.current ? { mode: modeRef.current } : {}),
                     ...(opts.planApproved ? { plan_approved: true } : {}),
                     /* THIS TURN ONLY: the refusal's "Send without <plugin>'s tools" names the plugin to leave out; nothing the owner set changes. */
                     ...(opts.without ? { tools: `without:${opts.without}` } : {}),
                     /* EDIT AND REGENERATE ARE THE SAME FIELD, and this is the whole client
                        half of both: the server moves the head beside the message being
                        replaced and appends there, so the ledger rows are identical in
                        shape to an ordinary turn's. */
                     ...(opts.replaces ? { replaces: opts.replaces } : {}),
                     /* AS DATA URLS, or ids of images the chat keeps, checked again by the server (`core/sessions/images.py`); a message with
                        images is never a steer there. An edit always sends its list: an empty one drops the question's images. */
                     ...(opts.images?.length || (opts.replaces && opts.images) ? { images: opts.images } : {}) },
                   (name, payload) => applyFrame(name, payload, {
                     ...into, addCost, rememberTrace,
                   }), controller.signal);
      /* STOPPED WITH A MESSAGE WAITING: the server has started the next run with it, so this tab follows it in place, one flow, and the box stays busy
         until the last of them ends. */
      while (continued) {
        const carried = await carryOn(continued, target);
        continued = carried.next;
        paused = carried.paused;
      }
    } catch (error) {
      /* A DROPPED STREAM IS NOT A FAILED RUN, and a late socket error under an answer that
         already landed is not a dropped stream — `afterStreamBroke` draws both lines for
         `send()` and `resume()` alike. A server restart cuts every open stream, and without
         `GET /runs/{id}/stream` (replays the ring, goes live, falls back to the run row once
         the ring is collected) the chat would say `error: Failed to fetch` while the answer
         completed into the database unseen. */
      const adopted = !liveTrace.current.has(target) && error instanceof ApiError && error.status === 0
        ? await startedRun(target, clientMsgId, (id) => watching.current.has(id) || turnsRef.current.some((t) => t.traceId === id))
        : undefined;
      if (adopted?.messageId != null) into.patch({ messageId: adopted.messageId });
      const named = liveTrace.current.get(target) ?? adopted?.trace;
      if (named) liveTrace.current.set(target, named);       // so Stop can name it
      /* STOPPED BEFORE THE RUN NAMED ITSELF. Whether the server took the message is ASKED, not assumed: the route stores the
         message and starts the run before its first frame, so a stop a moment after Enter can land after both. Taken, the turn
         stays on the page as sent and stopped, and its run (when one started) is cancelled. Not taken, the bubble goes and the
         words go back into the box; the message is on the page either way. */
      if (!named && !settled && error instanceof DOMException && error.name === "AbortError") {
        const held = await heldByServer(target, clientMsgId);
        if (held.stored) {
          if (held.messageId != null) into.patch({ messageId: held.messageId });
          if (held.trace) {
            liveTrace.current.set(target, held.trace);
            into.patch({ traceId: held.trace });
            void api(`/runs/${encodeURIComponent(held.trace)}/cancel`, { method: "POST" }).catch(() => undefined);
          }
          await afterStreamBroke(error, settled, held.trace, into, controller.signal);
        } else {
          setTurns((prev) => prev.filter((t) => t.key !== key));
          unsent = true;
        }
      } else if (!named && !settled && opts.images?.length && error instanceof ApiError && error.status === 422) {
        setTurns((prev) => prev.filter((t) => t.key !== key));
        refused = error.message;
      } else {
        await afterStreamBroke(error, settled, named, into, controller.signal);
      }
    } finally {
      inflight.current.delete(target);
      /* THE TRACE ID SURVIVES A PAUSED SETTLE: `stop()` (`TurnStore.tsx`) reads `liveTrace`
         to find what to cancel, and a parked run has nothing else that names it — no
         controller to abort and no stream to close — so clearing it would leave a stop on a
         paused turn reaching nothing. `resume()` below deletes it once this trace's story is
         genuinely over (another pause, a deny, or the second leg finishing). */
      if (!paused) liveTrace.current.delete(target);
      /* THE BOX STAYS HELD ON A PAUSED SETTLE: the card is still waiting for a tap, and
         `resume()` below is the only path that lets it go from then on. */
      if (!paused) setBusyIn(target, false);
    }
    if (unsent) return "unsent";
    if (refused !== null) return { refused };
  }, [model, adopt, busyIn, claimPendingStop, inflight, liveTrace, nextTurn, setBusyIn,
      setTurns, steer, stop, carryOn]);

  /** Let go of busy for `session` — called once a pause's story is genuinely over: the resumed
   *  leg settled to something other than another pause, or there is no leg to resume at all
   *  (a deny), or a stop landed on the pause directly. */
  const settleBusy = useCallback((forSession: string) => {
    setBusyIn(forSession, false);
  }, [setBusyIn]);

  const withdraw = useCallback(async (forSession: string, messageId: number): Promise<boolean> => {
    const ownSteers = (change: (steers: Steer[]) => Steer[]) =>
      setTurns((prev) => prev.map((t) => (t.session === forSession && t.steers?.some((s) => s.messageId === messageId)
        ? { ...t, steers: change(t.steers ?? []) } : t)));
    try {
      await api(`/sessions/${encodeURIComponent(forSession)}/steers/${messageId}`, { method: "DELETE" });
      ownSteers((steers) => steers.filter((s) => s.messageId !== messageId));
      return true;
    } catch {
      /* 409: the run read it first, and the bubble says so. Anything else leaves it as it was. */
      ownSteers((steers) => steers.map((s) => (s.messageId === messageId ? { ...s, state: "read" as const } : s)));
      return false;
    }
  }, [setTurns]);

  /** Traces this tab is following a resume for — guards against a SECOND `resume()` for the
   *  same trace while the first is still open. Not `inflight`: that map is keyed by
   *  CONVERSATION and is what `stop()` reads to cancel a live POST, while a resumed leg is a
   *  GET that outlives the POST which paused it, so one guard cannot stand in for the other.
   *  Removed once the leg ends, unlike `watching` below, because a SECOND pause on the same
   *  trace (a run that asks twice) has to be followable again. */
  const resuming = useRef<Set<string>>(new Set());

  const resume = useCallback((traceId: string, follow = true,
                              answered?: Promise<DecideResult>) => {
    const owner = turns.find((t) => t.traceId === traceId);
    // No local turn owns this trace — a card decided from a reloaded, server-held row with
    // nothing live to write into. Nothing to carry forward from here; the ambient revision
    // stream and the next thread refetch are what update that view.
    if (!owner) return;
    if (!follow) {
      // A DENY IS ANSWERED BY THE SERVER, and the answer says which kind it was. A denied TOOL CALL is reported to the model and the run carries on (`resumed: true`:
      // it writes its closing words), so the leg is followed in THIS turn, as an Allow's is; taking it for a closed run left the paused turn's "Paused:" block standing
      // and let the thread adopt the running leg as a second turn with the owner's question drawn again. A deny that closed the run (a cloud ask, a task's
      // card) has no leg: the decide route's own answer is folded onto the pause. Held on `resuming` from the tap to the answer, so nothing adopts the run meanwhile.
      if (!answered) {
        liveTrace.current.delete(owner.session);
        settleBusy(owner.session);
        return;
      }
      if (resuming.current.has(traceId)) return;
      resuming.current.add(traceId);
      const turnTo = turnSinkByTrace(setTurns, traceId);
      const legsBefore = owner.trace.filter((line) => line.label === "resumed").length;
      // THE CARD IS DECIDED, so the turn is no longer waiting on the owner: it reads as running now, not when the server answers (a cold model takes a minute to), and the
      // "Paused:" sentence, the waiting count and the header go with it. A deny that closed the run, or one that failed, puts the pause back as it stood.
      const waiting = () => turnTo.patch({ state: owner.state, approvals: owner.approvals, output: owner.output });
      turnTo.patch({ state: "running", approvals: [], output: "" });
      void answered.then(
        (out) => {
          turnTo.addStep((steps) => applyDenied(steps, out));
          if (out.resumed !== true) { waiting(); return false; }
          let last: Turn["state"] | undefined;
          let settled = false;
          const patch = (change: Partial<Turn>) => {
            if (change.state) last = change.state;
            if (change.state === "done" || change.state === "failed" || change.state === "stopped" || change.state === "paused") settled = true;
            turnTo.patch(change);
          };
          const into = { ...turnTo, patch };
          const controller = new AbortController();
          return followResumedLeg(traceId, legsBefore, controller.signal, into, answered)
            .catch((error: unknown) => afterStreamBroke(error, settled, traceId, into, controller.signal))
            .then(() => last === "paused");
        },
        (error: unknown) => { waiting(); return cardChanged(error); },
      ).then((paused) => {
        resuming.current.delete(traceId);
        if (!paused) {
          // `close_denied_run` ended the run inside the decide request, or the leg ended: the trace is over for good, so nothing is left for a later `stop()` to find.
          liveTrace.current.delete(owner.session);
          settleBusy(owner.session);
        }
      });
      return;
    }
    if (resuming.current.has(traceId)) return;
    resuming.current.add(traceId);
    const rawInto = turnSinkByTrace(setTurns, traceId);
    // THE SAME TRACKING `send()` DOES, local to this call: whichever state the LAST patch sets
    // decides, once the stream ends, whether this leg re-parked (another card, later in the
    // same run) or genuinely finished. `settled` is `afterStreamBroke`'s own question — has a
    // real ending already landed, so a late socket error is meaningless rather than a drop.
    let last: Turn["state"] | undefined;
    let settled = false;
    const patch = (change: Partial<Turn>) => {
      if (change.state) last = change.state;
      if (change.state === "done" || change.state === "failed" || change.state === "stopped"
          || change.state === "paused") settled = true;
      rawInto.patch(change);
    };
    const into = { ...rawInto, patch };
    // THE REPLAY DOUBLES WHAT THIS TURN ALREADY REFLECTS — see `followResumedLeg`. This turn
    // carries exactly as many `resumed` lines as legs behind it: nothing else adds one.
    const alreadyResumedLegs = owner.trace.filter((line) => line.label === "resumed").length;
    const controller = new AbortController();
    let cardBack = false;
    void followResumedLeg(traceId, alreadyResumedLegs, controller.signal, into, answered)
      .then((changed) => { cardBack = changed; })
      .catch((error: unknown) => afterStreamBroke(error, settled, traceId, into,
                                                   controller.signal))
      .finally(() => {
        resuming.current.delete(traceId);
        if (last !== "paused" && !cardBack) {
          liveTrace.current.delete(owner.session);
          settleBusy(owner.session);
        }
      });
  }, [turns, settleBusy, setTurns, liveTrace]);

  /** Stop, for the host's own conversation — but a PAUSED turn is a different verb from a
   *  live one, and the store's own `stop()` only knows the live one: it waits for the run's
   *  OWN stream to end, and a parked run has no stream to end — it is sitting on a card. The
   *  server's closer for a stop against a PARKED run (`cancel.request` → `close_paused_run`,
   *  `core/security/approvals.py`) ends it inside the SAME transaction that answers this
   *  POST, with nobody subscribed to hear a frame, so there is nothing to wait for. This
   *  settles the moment the POST lands, through the one settle helper every other ending
   *  uses.
   *
   *  `reason` is a stop that says why (`PLAN_REJECTED`): it rides in the cancel's body, and the
   *  SERVER writes the matching sentence on the run and in the thread. `settledLine` is only
   *  what this turn shows until the refetch brings that stored sentence back — so the two must
   *  read alike, and a plain stop sends no body at all. */
  const cancelPaused = useCallback((settledLine: string, revivedTrace?: string,
                                     reason?: string): Promise<boolean> | false => {
    const why = reason ? { body: { reason } } : {};
    const owner = turns.find((t) => t.session === session && t.state === "paused");
    if (!owner?.traceId && revivedTrace) {
      // A held plan revived after a reload is not in `turns`: cancel its own trace, and
      // say it landed only when the server took it.
      return api(`/runs/${encodeURIComponent(revivedTrace)}/cancel`, { method: "POST", ...why })
        .then(() => { liveTrace.current.delete(session ?? ""); settleBusy(session ?? ""); return true; })
        .catch(() => false);
    }
    if (owner?.traceId) {
      const { key, traceId, session: ownerSession } = owner;
      return api(`/runs/${encodeURIComponent(traceId)}/cancel`, { method: "POST", ...why })
        .then(() => {
          // THE CARD GOES DEAD, not merely disabled: clearing `approvals`/`spec` is what
          // takes `PausedForApproval`/`PlanCard` off the turn, the same way a decided tap
          // does — a stopped run has nothing left to decide.
          setTurns((prev) => prev.map((t) => (t.key === key
            ? { ...t, state: "stopped" as const, approvals: [], spec: undefined,
                output: settledLine }
            : t)));
          liveTrace.current.delete(ownerSession);
          settleBusy(ownerSession);
          return true;
        })
        .catch((error: unknown) => {
          // NEVER SILENTLY: a stop the server refused is a card still live and tappable, and
          // the owner must not believe the tap worked. Unlike `TurnStore.tsx`'s own stop,
          // whose catch fires after the panel that named its turn may be long unmounted, this
          // callback found `owner` moments ago, so there is a real turn to write the failure
          // onto rather than a console nobody reads. STATE STAYS `paused`: nothing here
          // claims the run stopped, because it did not.
          const said = error instanceof Error ? error.message : String(error);
          setTurns((prev) => prev.map((t) => (t.key === key
            ? { ...t, output: `${t.output}\n\nStop was not accepted (${said}) — the card `
                             + "above is still live; tap it, or try Stop again." }
            : t)));
          return false;
        });
    }
    return false;
  }, [turns, session, settleBusy, setTurns, liveTrace]);

  const stopMine = useCallback(() => {
    const line = "Stopped by you while it was waiting; nothing it was waiting to do has run.";
    if (!cancelPaused(line)) stop(session);
  }, [cancelPaused, stop, session]);

  /** Reject on the plan card: the same cancel as a stop, but it says why, and the turn settles
   *  on the page's own line. The server stores that same line on the run and in the thread, so
   *  the words the card showed are the words the conversation keeps through a refetch. */
  const rejectPlan = useCallback(async (revivedTrace?: string): Promise<boolean> => {
    const landed = cancelPaused(PLAN_REJECTED.says, revivedTrace, PLAN_REJECTED.reason);
    return landed ? landed : false;
  }, [cancelPaused]);

  const watch = useCallback((traceId: string, prompt: string) => {
    const here = session ?? "";
    if (!traceId || watching.current.has(traceId)) return;
    /* NOT IF THIS TAB IS ALREADY THE ONE RUNNING IT: `inflight` holds a controller for a
       conversation this tab launched, and adopting our own run would put a second turn on
       screen for work the first already renders. */
    if (inflight.current.has(here)) return;
    /* NOR A LEG `resume()` IS FOLLOWING: a read that says "running" while this tab waits on its own tap's answer, or follows the leg it
       started, would add a second turn and a second follower for the run the first already draws (two questions, two cards). Held
       through the wait for the answer and until the leg's stream ends (`resuming`), so a leg that ended unseen, or whose answer was
       lost after the leg was taken up, is still found by the read that follows: that rescue is this function's alone. */
    if (resuming.current.has(traceId)) return;
    watching.current.add(traceId);

    /* A RUN WE GAVE UP ON IS ADOPTED IN THE SAME TURN: a second would stand beside the failed one for a run
       that is going on. */
    const failed = turnsRef.current.find((t) => t.session === here && t.traceId === traceId && t.state === "failed");
    const key = failed?.key ?? ++nextTurn.current;
    const into = turnSink(setTurns, key);

    const adopted: Turn = {
      key, session: here, prompt, output: "", trace: [], state: "running" as const,
      approvals: [], spent: 0, startedMs: Date.now(), thinking: [],
      steps: [promptStep(prompt, Date.now())],
      traceId,
    };
    setTurns((prev) => (prev.some((t) => t.key === key)
      ? prev.map((t) => (t.key === key ? adopted : t)) : [...prev, adopted]));

    /* NOT REGISTERED IN `inflight`: that map is what `stop()` reads, so a watching tab in it
       would let this tab's stop button abort its own SUBSCRIPTION while telling the reader it
       had stopped the run. Stopping somebody else's run would be a server call, not an
       abort. */
    const controller = new AbortController();
    /* THE BOX IS BUSY FOR AN ADOPTED RUN, as it is for one this tab started: a reload mid-run, or a run begun in another tab, must still show Stop (which cancels by
       `liveTrace`, not by a controller this tab does not hold) and make a message typed now a steer, not a second turn beside the run. Let go when the run's stream ends,
       except on a pause, where the card is what holds the box and `resume()` lets go (`send` does the same). */
    let last: Turn["state"] | undefined;
    const followed = { ...into, patch: (change: Partial<Turn>) => { if (change.state) last = change.state; into.patch(change); } };
    liveTrace.current.set(here, traceId);
    setBusyIn(here, true);
    /* LET GO OF THE TRACE only when the run could not be rejoined: a run that ended stays held, or the
       thread's next read, which may still call it live for a moment, would adopt it a second time. */
    void followRun(traceId, controller.signal, followed).then((rejoined) => {
      if (!rejoined) watching.current.delete(traceId);
    }).finally(() => {
      /* ONLY IF THIS RUN IS STILL THE CONVERSATION'S: a message that outlived it (`accepted`) started the next run, and the thread's read adopts that one before this ends. */
      if (last === "paused" || liveTrace.current.get(here) !== traceId) return;
      liveTrace.current.delete(here);
      setBusyIn(here, false);
    });
  }, [session, inflight, liveTrace, nextTurn, setBusyIn, setTurns]);

  return { turns, busy: busyIn(session), send, stop: stopMine, rejectPlan, watch, resume, settleBusy, withdraw,
           stopping: stoppingIn(session) };
}
