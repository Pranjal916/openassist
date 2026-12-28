/* The thread merge: one conversation, two sources, and the rules for who owns each turn.
 *
 * Extracted from `surfaces/chat/Chat.tsx` when the entry view crossed its composition ceiling —
 * this is pure arithmetic over two lists, no hooks, no fetches, and the view is
 * composition and routing. The comments travelled with the code because each rule here
 * was paid for by a driven regression, named inline.
 */
import type { SpanFrame } from "../../contract/wire";
import { PAUSED } from "../../kernel/lib/parked";
import type { Message, Turn } from "../../kernel/lib/turntypes";

type LiveInfo = {
  state?: string; trace_id?: string;
  spec?: Turn["spec"]; spec_prompt?: string; asked_id?: number | null;
} | null | undefined;

/* The states in which the server's settled copy is the newer truth. `paused` joined this set
   the same day `chatframes.ts` started writing it: a `needs_spec` pause carries no
   `approvals` (its card is the `PlanCard`, keyed off `spec`/`specPrompt` instead), so the OTHER
   half of this file's staleness check — `turn.approvals.length > 0` — cannot catch a spec
   pause resolved somewhere this tab never watched. Without `paused` here, that turn would
   render its own stale card forever instead of the served row that replaced it. */
const OURS_IS_STALE = new Set(["reconnecting", "stopped", "failed", "paused"]);

/** Is the stored user row `m` the question the live `turn` draws? BY ITS ROW ID when the turn knows it (the `accepted` frame names it), so the
 *  same words sent again, from this tab or another, are never taken for it and hidden; by the words only for a turn that was never
 *  told its row. */
function isItsQuestion(turn: Turn, m: Message): boolean {
  const id = turn.messageId ?? turn.askedId;
  return id != null ? m.id === id : m.content === turn.prompt;
}

export function mergeThread(
  mine: Turn[], served: Message[], sessionId: string | undefined, liveInfo: LiveInfo,
): { live: Turn[]; shown: Turn[]; streaming: Turn | undefined; messages: Message[];
     staleParked: Turn[]; stored: Map<string, SpanFrame[]> } {
  const superseded = new Set(
    served.filter((m) => m.trace_id && m.role !== "user" && !PAUSED.has(m.status || ""))
      .map((m) => m.trace_id));
  /* A TURN THAT ANOTHER TURN REPLACES IS NOT DRAWN: Retry on a failed turn and Regenerate send the same question again with `replaces`, and the old turn stays in this
     tab's store with its own copy of the question. The stored thread names the new one's branch only once it is read again, which waits for nothing to be in flight. */
  const replaced = new Set(mine.map((t) => t.replacesId).filter((id): id is number => id != null));
  const live = mine.filter((turn) => !(
    turn.traceId && superseded.has(turn.traceId)
    && (turn.approvals.length > 0 || OURS_IS_STALE.has(turn.state))) && !(turn.messageId != null && replaced.has(turn.messageId)));
  /* A PAUSE DECIDED ELSEWHERE — another tab, the CLI — is exactly what the drop above is FOR:
     the served row for this trace is no longer parked, so the stale local card has to go.
     But the drop is a RENDER decision only, and `busy`/the queue live in `useChatTurn`'s own
     store, which this function cannot reach and was never told the decision landed — nothing
     here ran the `resume()` that would ordinarily settle them. Named so `Chat.tsx` can hand
     each one to `settleQueue` without recomputing "is this turn gone" a second time from a
     diff against `mine`. Narrower than the drop condition above on purpose: `state ===
     "paused"` is always in `OURS_IS_STALE`, so it needs no `approvals.length` check of its
     own, and it is the one state a stuck composer is actually about — a card that stopped
     being tappable with nobody around to say so. */
  const staleParked = mine.filter((turn) =>
    turn.state === "paused" && turn.traceId && superseded.has(turn.traceId));

  /* A HELD PLAN, REVIVED. The spec used to exist only on the done frame, so a
     `needs_spec` pause was recoverable exactly as long as the tab that made it stayed on
     the page — the run held, the money unspent, the only control that could release it
     off screen (probed at an old tag: this never worked). The server recomposes the
     card's three fields from the run's own row on the session detail; this synthesises a
     settled local turn from them, which re-enters the EXISTING render path — same
     PlanCard, same ownership rule hiding the server's status rows — and steps aside the
     moment a real local turn owns the trace. */
  const revived: Turn[] = (
    liveInfo?.state === "paused" && liveInfo.spec && liveInfo.trace_id
    && !live.some((t) => t.traceId === liveInfo.trace_id)
    /* …and not once the owner has ANSWERED it. Accept, and Change… sent, send a turn that REPLACES the plan's question; that turn is
       local and running, while the stored thread (`live` here) is not read again until nothing is in flight, so the card would sit
       beside the run it started, and a second Accept would queue behind it. A local turn that replaces the question is the answer. */
    && !mine.some((t) => liveInfo.asked_id != null && t.replacesId === liveInfo.asked_id)
    /* …and only while the pause is the conversation's LAST word. `live_run` answers
       over every message in the session, but an edited-and-sent plan forks past the held
       row — the run row keeps `needs_spec` forever, and a revival keyed on it alone
       resurrected the card beside the answer that replaced it (caught by the browser
       journey the same hour this shipped). A pause with anything settled after it is
       history, not a question. */
    && (() => {
      const lastAssistant = [...served].reverse().find((m) => m.role !== "user");
      return lastAssistant?.trace_id === liveInfo.trace_id
        && (lastAssistant.status || "") === "needs_spec";
    })()
  ) ? [{
    key: -1, startedMs: Number([...served].reverse().find((m) => m.role !== "user")?.created_ms) || 0,
    session: sessionId || "",
    prompt: [...served].reverse().find((m) => m.role === "user"
                                      && m.id === liveInfo.asked_id)?.content || "",
    output: "", trace: [], state: "done", approvals: [], steps: [],
    spent: 0, traceId: liveInfo.trace_id,
    spec: liveInfo.spec, specPrompt: liveInfo.spec_prompt || "",
    /* `messageId`, because that is the field the PlanCard actually sends as `replaces` —
       the question this preview stands in for. Learned by the journey failing the wire
       assertion: the edited plan APPENDED instead of replacing, which is two turns about
       one question. */
    messageId: liveInfo.asked_id ?? undefined,
    askedId: liveInfo.asked_id ?? undefined,
  }] : [];
  const shown = [...live, ...revived];

  const ours = new Map(shown.filter((t) => t.traceId).map((t) => [t.traceId as string, t]));
  const drop = new Set<number>();
  /* WHAT THE STORED THREAD SAYS OF A TURN THIS TAB OWNS. The live turn is drawn in place of its stored row for as long as the tab holds it, so the frames it
     watched are all the receipt had, and a frame carries nothing of the background tasks the turn started. The stored row's work does (their calls, and how many are
     not over), and it is read again whenever the sessions revision moves, so the receipt takes it from here. */
  const stored = new Map<string, SpanFrame[]>();
  served.forEach((m, i) => {
    const owner = m.trace_id ? ours.get(m.trace_id) : undefined;
    if (!owner || m.kind === "compaction") return;          // a pass's divider is no row the live turn draws (`threadOrder.ts`)
    if (m.role !== "user" && !PAUSED.has(m.status || "") && m.work?.length && m.trace_id) stored.set(m.trace_id, m.work);
    drop.add(m.id);
    const before = served[i - 1];
    if (before && before.role === "user" && isItsQuestion(owner, before)) drop.add(before.id);
  });
  /* A TURN THAT REPLACES A QUESTION (Retry, Regenerate, Accept plan, Change…) draws that question itself, and the stored thread is not read again while it is in flight,
     so the question it replaces, and the answer it had (the failed turn, the held plan), are still in `served` and drew the owner's words a second time above the new
     turn. They are the old version: the server keeps them as the other branch, and a read after the turn settles has the new one alone. */
  live.forEach((turn) => {
    const at = turn.replacesId == null ? -1 : served.findIndex((m) => m.id === turn.replacesId && m.role === "user");
    if (at < 0) return;
    for (let i = at; i < served.length && (i === at || served[i]!.role !== "user"); i++) drop.add(served[i]!.id);
  });
  /* A MESSAGE SENT WHILE THE RUN WENT IS DRAWN BY THE TURN, WHICH HOLDS IT, NOT BY ITS STORED ROW: a tab reloaded while a message was pending is handed the row by the thread read and the
     message again by the run's replayed `steered` frame, and drew it twice. A stored row the turn names by its id is the turn's. */
  const steered = new Set(shown.flatMap((turn) => (turn.steers ?? []).map((steer) => steer.messageId)).filter((id): id is number => id != null));
  served.forEach((m) => { if (steered.has(m.id)) drop.add(m.id); });
  const streaming = shown.find((turn) => turn.state === "running");
  const tail = served[served.length - 1];
  /* THE QUESTION OF THE LAST TURN DRAWN LIVE, stored with no answer after it yet, is that turn's: the turn draws it. Not only while it streams: a run adopted after
     a reload mid-stream ends before the thread is read again, and its question was drawn twice until the next load. */
  const last = shown[shown.length - 1];
  const owner = streaming ?? (last && !(last.traceId && served.some((m) => m.trace_id === last.traceId)) ? last : undefined);
  if (owner && tail && tail.role === "user" && isItsQuestion(owner, tail)) {
    drop.add(tail.id);
  }
  const messages = served.filter((m) => !drop.has(m.id));
  return { live, shown, streaming, messages, staleParked, stored };
}
