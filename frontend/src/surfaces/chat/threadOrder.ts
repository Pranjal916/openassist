/* ONE TIMELINE, NOT TWO LISTS — the merge `Thread.tsx` renders from, extracted so a second
 * reader (the pending-card dock: "is the paused turn still the newest thing here, or did
 * something land after it") answers the same question from the same ordering rather than
 * recomputing a second one that could quietly disagree with what is on screen.
 *
 * Pulled out of `Thread.tsx` rather than duplicated into the dock, for `branches.ts`'s own
 * reason: this is pure arithmetic over `messages`/`turns`/`tree`/`headId`, none of it needs a
 * render pass to be true, and a second copy is a second place the rule could drift.
 *
 * Named `threadOrder`, not `timeline` — `Timeline.tsx` already owns that name two files over,
 * and the two differ only in case, which a case-insensitive filesystem treats as one file.
 */
import { pathTo } from "./branches";
import type { SpanFrame } from "../../contract/wire";
import type { Message, Turn } from "../../kernel/lib/turntypes";

export type TimelineEntry = { at: number; message?: Message; turn?: Turn };

/** WHICH TURNS ARE ON THE BRANCH YOU ARE LOOKING AT, and which stored rows they are already
 *  drawing — see `Thread.tsx`'s own long comment on this for the two ways one message reaches
 *  the list twice and the one way it reaches it zero times if the order is wrong. This is
 *  that same computation, verbatim, so both readers stay honest with each other.
 */
export function buildTimeline(
  messages: Message[], turns: Turn[], tree: Message[] | undefined,
  headId: number | null | undefined,
): TimelineEntry[] {
  const onBranch = pathTo(tree, headId);
  const drawn = turns.filter((turn) => {
    if (!turn.messageId || onBranch.size === 0) return true;
    return onBranch.has(turn.messageId);
  });
  const live = new Set<number>();
  const byTrace = new Set(drawn.map((t) => t.traceId).filter(Boolean) as string[]);
  drawn.forEach((turn) => {
    if (turn.messageId) live.add(turn.messageId);
    if (turn.answerId) live.add(turn.answerId);
  });

  let mark = 0;
  const entries: TimelineEntry[] = [];
  messages.forEach((message) => {
    mark = Number(message.created_ms) || mark;
    if (live.has(message.id)) return;
    /* A COMPACTION'S DIVIDER IS NOT THE TURN'S TO DRAW: the turn draws its question and its answer, and the line its pass left after them carries the same trace. Skipped
       with them, it showed only after a reload. */
    if (message.trace_id && byTrace.has(message.trace_id) && message.kind !== "compaction") return;
    entries.push({ at: mark, message });
  });
  drawn.forEach((turn) => entries.push({ at: turn.startedMs, turn }));
  entries.sort((a, b) => a.at - b.at);
  return entries;
}

/** WHAT THE READER WOULD CALL NEW CONTENT: a string that changes when a message or a turn gains substance (a row, an answer
 *  growing word by word, a step, a card, a state) and is the same for a re-render that rebuilt the same arrays. A pinned
 *  thread follows the bottom when this changes. It must not follow on a commit alone: `Chat` re-renders for reasons that add
 *  nothing (a refetch, a clock in the head), and a pinned reader who has just opened a receipt or a Steps block has made the
 *  column taller themselves, so a follow keyed on "a commit happened and the height grew" carries them past the control
 *  they used. */
export function arrivals(messages: Message[], turns: Turn[]): string {
  const last = messages[messages.length - 1];
  return [
    messages.length, last?.id ?? "", last?.content?.length ?? 0, last?.status ?? "",
    ...turns.map((t) => `${t.key}.${t.state}.${t.output.length}.${t.steps?.length ?? 0}.${t.approvals.length}.${t.spec ? 1 : 0}.${t.said?.length ?? 0}.${t.steers?.length ?? 0}`),
  ].join("|");
}

/** WHERE A RUN'S WORK IS DRAWN AROUND THE MESSAGES THE OWNER SENT IT, on a thread read back, as a turn watched live draws it (`Thread.saidSpans`): the
 *  answer the run had given in front of a message (`append_before`) draws, with it, the calls begun since the block before it, and the run's last answer
 *  draws the rest. The loop reads a message before its next call, so a call begun before the message was sent is one it made before reading it. A message
 *  read with no answer in front of it draws no calls of its own: an empty "Used 4 tools" above it read as an answer, so those calls stay
 *  with the next answer. Keyed by the answer row each share is drawn on; a run no message was read by is not in the map, and its answer draws all its work. */
export function workAround(messages: Message[]): Map<number, SpanFrame[]> {
  const out = new Map<number, SpanFrame[]>();
  const traces = new Set(messages.filter((m) => m.role === "user" && m.steer === "read" && m.trace_id).map((m) => m.trace_id as string));
  for (const trace of traces) {
    const answer = [...messages].reverse().find((m) => m.trace_id === trace && m.role === "assistant" && !m.kind && m.work?.length);
    if (!answer) continue;
    let rest = answer.work ?? [];
    messages.forEach((message, at) => {
      if (message.trace_id !== trace || message.role !== "user" || message.steer !== "read") return;
      const above = messages[at - 1];
      if (!(above && above.role === "assistant" && above.trace_id === trace && !above.kind && above !== answer)) return;
      const sent = Number(message.created_ms) || 0;
      const before = rest.filter((span) => (span.ts ?? 0) - (span.latency_ms ?? 0) < sent);
      rest = rest.filter((span) => !before.includes(span));
      out.set(above.id, before);
    });
    out.set(answer.id, rest);
  }
  return out;
}
