/* THE FLOATING APPROVAL SHEET.
 *
 * WHERE THE PROTOTYPE PUT IT. Approvals are bottom-anchored above the composer — a
 * floating sheet, never a row in the transcript. The transcript keeps the pause marker
 * (the "Paused:" line and the dashed turn summary) so the pause is visible where it
 * happened, but the thing you tap lives here, in the one place that can never scroll
 * away: in-flow between the thread and the composer, which both stay put while the
 * thread scrolls.
 *
 * ONE HOME FOR THE DECIDE LOGIC. This reuses `PausedForApproval` for live turns and
 * `ApprovalCard` for stored rows — the same components, the same POST, the same
 * fingerprint and stale-card semantics — so there is no second decision implementation
 * to drift. `PendingDock.tsx` used to do this job only once the card had scrolled out
 * of view; with the card no longer in the thread at all, "buried" cannot happen and the
 * dock is deleted.
 *
 * WHAT IT SHOWS. A helper's card (a background task's, in this conversation) as well as the turns' own. Live paused turns (`turn.state === "paused"`, from `useChatTurn`) and
 * stored pause rows (`message.status === "needs_approval"`, fetched from `/approvals`
 * and matched on `trace_id`, the same read `HeldHere` does). The sheet renders only
 * when at least one card exists, live or stored — never an empty "waiting on you"
 * while a fetch is in flight. Decided rows are filtered out here: the sheet holds only what is still
 * waiting on the owner and never invents a state the row does not have.
 *
 * PHONE. The sheet is in normal flow above the composer, so it is always on screen;
 * the card's action row wraps but is never clipped, which is what "actions always
 * visible" means here.
 *
 * IT FOLDS TO ONE LINE. Open, the sheet is about half the window, and at 1366×768 it left the conversation 38px: a whole later turn
 * (its commands, its steer, its answer) ran out of sight behind a helper's card that waits a day. So the sheet has a head with Hide, and hidden it is
 * one amber bar ("2 waiting on you · Search the web") with Show. It hides by itself
 * when the owner sends a message (they moved on; the thread is what they are reading) and opens by itself when a card it has not shown arrives. A card
 * folded away is not mounted, so its Y/T/N keys cannot answer a call the owner cannot see.
 *
 * IT OPENS FOLDED WHEN THE THREAD HAS GONE ON PAST ITS CARDS, and the owner's Hide or Show is kept per chat across a reload (reopened, the
 * sheet took 422px and left the conversation two lines, and Hide was gone). Open by itself only for a card the thread's last turn is waiting on: that card
 * is the question. A helper's card under an answer, or a card left in a chat the owner moved on in, is the one amber bar.
 */
import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import type { Approval, DecideResult } from "../../kernel/lib/approvaltypes";
import type { Message, Turn } from "../../kernel/lib/turntypes";
import { ApprovalCard } from "../../kernel/shell/ApprovalCard";
import { decidedIds, subscribeDecisions, type Verb } from "../../kernel/shell/decisionRecords";
import { cardHead } from "../../kernel/lib/cardTitle";
import { isPrivate, privateTitle } from "../../kernel/shell/words";
import { PausedForApproval } from "./Turn";

/** What the owner last chose for the sheet, per conversation: folded or shown, over these cards. It holds while every card the sheet holds is one of
 *  them, so a reopened chat keeps the owner's Hide or Show and a card that is new is judged afresh (`asks`). Kept in this browser's storage, so a reload
 *  keeps it; a storage that cannot be read or written leaves it to this tab. */
type Chose = { folded: boolean; ids: ReadonlySet<number> };
const SHEET_KEY = "oa.sheet.";
const chosen = new Map<string, Chose>();

function choiceIn(where: string): Chose | undefined {
  try {
    const kept = JSON.parse(localStorage.getItem(SHEET_KEY + where) ?? "null") as { folded?: unknown; ids?: unknown } | null;
    if (kept && typeof kept.folded === "boolean" && Array.isArray(kept.ids)) {
      return { folded: kept.folded, ids: new Set(kept.ids.filter((id): id is number => typeof id === "number")) };
    }
  } catch { /* no storage: this tab only */ }
  return chosen.get(where);
}

function choose(where: string, folded: boolean, ids: readonly number[]): void {
  chosen.set(where, { folded, ids: new Set(ids) });
  try { localStorage.setItem(SHEET_KEY + where, JSON.stringify({ folded, ids })); } catch { /* no storage: this tab only */ }
}

/** Whether `card` is the question the thread ends on: a card of the run the last turn is (the live turn this tab drew last, else the last stored row when
 *  it is the assistant's), or a card that belongs to no run (a task made here) raised since the owner last spoke. Any other card has the conversation below it. */
function asksNow(card: Approval, turns: Turn[], messages: Message[]): boolean {
  if (card.trace_id == null) {
    if (turns.length) return false;
    const spoke = messages.filter((m) => m.role === "user").at(-1)?.created_ms;
    return spoke == null || (card.requested_at ?? 0) >= spoke;
  }
  const live = turns.at(-1);
  if (live) return live.traceId === card.trace_id;
  const row = messages.at(-1);
  return Boolean(row && row.role === "assistant" && row.trace_id === card.trace_id);
}

export function ApprovalSheet({ messages, turns, onApprovalDecided, session, onOpen }: {
  messages: Message[];
  turns: Turn[];
  /** The conversation on screen: a card that belongs to no run but was raised here (a task made in this chat, `TASK:create`) is drawn in it too. */
  session?: string;
  /** `Chat.tsx`'s bridge from a tap on any card in the sheet to `useChatTurn`'s
   *  `resume()` and the thread's own refetch — the same bridge the inline cards used. */
  onApprovalDecided?: (traceId: string, verb: Verb, answered?: Promise<DecideResult>) => void;
  /** Told how many cards are open here, or null before the stored ones are read: a tap closes its card at once, so the composer's line and the
   *  run's pill can stop saying a card waits at the decision, not at the server's next read (m16). */
  onOpen?: (open: number | null) => void;
}) {
  /* A TAP DECIDES AT ONCE; the turn leaves `paused` only seconds later — the resumed
     leg's frame for an approve, the refetch with the superseding row for a deny. The
     sheet answers "is anything here still waiting on the owner" from the decision
     records too — one subscription for the whole list — so it closes on the decision
     rather than on the state the turn will reach. A tap that genuinely failed removes
     its record (the card's own catch), which reopens the card; the quiet record line
     stays the thread's (`DecisionRecords`), so a decided turn is drawn exactly once. */
  const [decisionTick, decisionsChanged] = useReducer((n: number) => n + 1, 0);
  useEffect(() => subscribeDecisions(() => decisionsChanged()), []);
  /* WHETHER A LIVE CARD'S ALLOW ASKS FOR THE PASSWORD is the list's word (K2): the run's frame was read once, as the run paused, and the list is
     read over the same link as the decide, again whenever the cards move. A card the decide still asks for opens the field on its answer. */
  const moved = useRevision("approvals");
  const [listed, setListed] = useState<ReadonlyMap<number, Approval>>(new Map());
  const liveIds = turns.flatMap((t) => (t.state === "paused" ? t.approvals.map((a) => a.id) : [])).join(",");
  const live = useMemo(
    () => turns
      .filter((t) => t.state === "paused" && t.approvals.length > 0)
      .map((turn) => ({
        turn,
        open: turn.approvals.filter(
          (a) => !a.decided_at && !decidedIds(turn.traceId).has(a.id))
          .map((a) => { const read = listed.get(a.id); return read ? { ...a, password_for: read.password_for, password_acts: read.password_acts } : a; }),
      }))
      .filter((e) => e.open.length > 0),
    // `decisionTick` is the records map's change signal; `decidedIds` reads it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [turns, decisionTick, listed],
  );
  const storedIds = useMemo(
    () => [...new Set(
      messages
        .filter((m) => m.status === "needs_approval" && m.trace_id)
        .map((m) => m.trace_id as string),
    )],
    [messages],
  );
  // A stored pause row's live card: one `/approvals` read partitioned by trace_id, the
  // same fetch `HeldHere` (one-turn page) does for a single trace.
  const [stored, setStored] = useState<Approval[] | null>(null);
  useEffect(() => {
    if (storedIds.length === 0) { setStored([]); return; }
    let alive = true;
    api<Approval[]>("/approvals").then(
      (all) => {
        if (alive) setStored(all.filter((r) => r.trace_id != null && storedIds.includes(r.trace_id)
          && !r.decided_at));
      },
      () => { if (alive) setStored([]); },
    );
    return () => { alive = false; };
  }, [storedIds]);
  // A stored row tapped in this tab carries its decision in the records map before the
  // next fetch stamps `decided_at` — filtered here for the same close-on-the-decision.
  const openStored = useMemo(
    () => (stored ?? []).filter((r) => !decidedIds(r.trace_id).has(r.id)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [stored, decisionTick],
  );
  /* A CARD RAISED HERE THAT BELONGS TO NO RUN: a task made in this chat files a card to turn it on, and the run that made it has ended, so no pause
     in the thread holds it. The server names the chat it was made in (`approval_queue._task_chats`), and it is drawn here as the file-write card is.
     Read again when the approvals move; a card tapped here leaves at the tap and comes back on Undo. */
  const [raised, setRaised] = useState<Approval[]>([]);
  const [tapped, setTapped] = useState<ReadonlySet<number>>(new Set());
  useEffect(() => {
    if (!session && !liveIds) { setRaised([]); return; }
    let alive = true;
    api<Approval[]>("/approvals").then(
      (got) => {
        if (!alive) return;
        const all = Array.isArray(got) ? got : [];
        setListed(new Map(all.map((r) => [r.id, r])));
        setRaised(session ? all.filter((r) => r.session_id === session && !r.decided_at && (r.trace_id ? true : r.kind === "task_create")) : []);
      },
      () => { if (alive) setRaised([]); },
    );
    return () => { alive = false; };
  }, [session, moved, liveIds]);
  /* AND A CARD A HELPER RAISED (a background task of a turn here, `Helpers.tsx`): its run is this conversation's, it is no turn of this tab's and it has no row in the
     thread yet (its report row waits behind the parent's answer), so it is drawn here, where the owner is, and never only on the Approvals page. A card a live or stored
     pause above already draws is left to that one. */
  const shownHere = new Set<string>([...turns.map((t) => t.traceId).filter((t): t is string => Boolean(t)), ...storedIds,
    ...messages.filter((m) => !m.kind && m.trace_id).map((m) => m.trace_id as string)]);
  const openRaised = raised.filter((r) => !tapped.has(r.id) && !(r.trace_id && shownHere.has(r.trace_id)));
  const tap = (id: number, outcome: Promise<"posted" | "undone">) => {
    setTapped((now) => new Set(now).add(id));
    void outcome.then((how) => { if (how === "undone") setTapped((now) => { const next = new Set(now); next.delete(id); return next; }); });
  };
  const cards = [...live.flatMap((e) => e.open), ...(stored === null ? [] : openStored), ...openRaised];
  const openCount = stored === null ? null : cards.length;
  useEffect(() => { onOpen?.(openCount); }, [onOpen, openCount]);
  const where = session ?? "";
  const [, refold] = useReducer((n: number) => n + 1, 0);
  const choice = choiceIn(where);
  const folded = cards.length > 0 && (choice && cards.every((row) => choice.ids.has(row.id))
    ? choice.folded
    : !cards.some((row) => asksNow(row, turns, messages)));
  const fold = (ids: readonly number[]) => { choose(where, true, ids); refold(); };
  const unfold = () => { choose(where, false, cards.map((row) => row.id)); refold(); };
  /* THE OWNER SENT A MESSAGE: a new turn of theirs is running, so the cards waiting fold over and the thread gets the room. A card that turn raises is
     a card the fold has not seen, so it opens the sheet again. */
  const last = turns.at(-1);
  const lastRunning = last && last.state === "running" ? last.key : null;
  const seenTurn = useRef(lastRunning);
  const idsNow = cards.map((row) => row.id).join(",");
  useEffect(() => {
    if (seenTurn.current === lastRunning) return;
    seenTurn.current = lastRunning;
    if (lastRunning !== null) fold(idsNow ? idsNow.split(",").map(Number) : []);
    // `fold` is this render's closure over `where`; the ids are read from `idsNow` at the moment the turn started.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastRunning]);
  if (cards.length === 0) return null;
  const first = cards[0]!;
  /* SAID TO A SCREEN READER as it arrives (m18), and how to reach it from the box. */
  const said = <p role="status" className="sr-only">{`Waiting for you: ${isPrivate(first) ? privateTitle(first) : cardHead(first).question}${cards.length > 1 ? ` and ${cards.length - 1} more` : ""}. Shift+Tab from the message box reaches it.`}</p>;
  if (folded) {
    return (
      <section data-testid="approval-sheet" data-folded="true" role="region" aria-label="Waiting on you"
        className="mx-auto mb-2 w-[calc(100%-1.5rem)] max-w-[700px] shrink-0 p-1">
        {said}
        {/* The bar is the width of the card it stands for (`HELD_FRAME`), so folding and showing never moves the left edge. */}
        <button type="button" data-testid="approval-sheet-show" aria-expanded="false" onClick={unfold}
          title="Show what waits on you"
          style={{ boxShadow: "0 0 0 1.5px var(--signal-solid), var(--elev-1)" }}
          className="flex h-10 w-full max-w-[62ch] min-w-0 items-center gap-2 rounded-card bg-surface px-3 text-left text-ui text-fg">
          <span aria-hidden="true" className="inline-block size-2 shrink-0 rounded-full bg-signal-solid" />
          <span className="shrink-0 font-medium">{cards.length === 1 ? "1 waiting on you" : `${cards.length} waiting on you`}</span>
          <span className="min-w-0 truncate text-fg-dim">· {isPrivate(first) ? privateTitle(first) : cardHead(first).question}{cards.length > 1 ? ` and ${cards.length - 1} more` : ""}</span>
          <span className="ml-auto shrink-0 font-medium text-brand">Show</span>
        </button>
      </section>
    );
  }
  // NO FRAME OF ITS OWN: each card is the one frame (`HELD_FRAME`), so the thread never shows a card inside a card. The sheet only lays the cards out above the
  // composer, and scrolls if several together are taller than half the window.
  return (
    <section data-testid="approval-sheet" role="region" aria-label="Waiting on you"
      className="mx-auto mb-2 flex w-[calc(100%-1.5rem)] max-w-[700px] max-h-[55vh] max-nav:max-h-[56dvh] shrink-0 flex-col overflow-y-auto p-1">
      {said}
      <div className="sticky -top-1 z-10 flex w-full max-w-[62ch] items-center justify-end gap-2 bg-bg px-1 py-0.5 text-meta">
        <button type="button" data-testid="approval-sheet-hide" aria-expanded="true" onClick={() => fold(cards.map((row) => row.id))}
          title="Fold the cards to one line; they keep waiting"
          className="rounded-sm px-1.5 py-0.5 font-medium text-fg-dim hover:text-fg">Hide</button>
      </div>
      {live.map(({ turn, open }) => (
        <PausedForApproval key={turn.key} traceId={turn.traceId}
          approvals={open}
          onDecided={onApprovalDecided} />
      ))}
      {openStored.map((row) => (
        <ApprovalCard key={row.id} row={row}
          onDecided={(verb, answered) =>
            onApprovalDecided?.(row.trace_id as string, verb, answered)} />
      ))}
      {openRaised.map((row) => (
        <div key={row.id} data-card-id={row.id}>
          <ApprovalCard row={row} onTap={(_verb, outcome) => tap(row.id, outcome)} />
        </div>
      ))}
    </section>
  );
}
