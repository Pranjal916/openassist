/* `mergeThread`'s `staleParked`: a pause decided elsewhere (another tab, the CLI, a reload
 * somewhere else while this one sat open) makes the served row for that trace stop being
 * PAUSED. The drop that follows — the local turn's own card leaving `shown` — is a render
 * decision only, and this is the list `Chat.tsx` hands to `settleQueue` so the composer's
 * busy flag and queue hear about the decision too, rather than staying stuck on a card that
 * no longer exists anywhere but this tab's own state.
 */
import { describe, expect, it } from "vitest";

import { mergeThread } from "../src/surfaces/chat/merge";

import type { Message, Turn } from "../src/kernel/lib/turntypes";

function pausedTurn(extra: Partial<Turn> = {}): Turn {
  return {
    key: 1, startedMs: 1_000, session: "s1", prompt: "do it",
    output: "Paused: needs your approval before it can run.",
    trace: [], state: "paused", approvals: [{ id: 1 } as never], spent: 0, steps: [],
    traceId: "t-elsewhere", ...extra,
  };
}

const DECIDED_ELSEWHERE: Message = {
  id: 9, seq: 9, role: "assistant", status: "ok", trace_id: "t-elsewhere",
  created_ms: 2_000, content: "the answer, once the pause was decided somewhere else",
};

const STILL_PAUSED: Message = {
  id: 9, seq: 9, role: "assistant", status: "needs_approval", trace_id: "t-elsewhere",
  created_ms: 2_000, content: "Paused: needs your approval before it can run.",
};

describe("mergeThread's staleParked", () => {
  it("names a local paused turn whose served row moved on without this tab", () => {
    const { staleParked, live, shown } = mergeThread(
      [pausedTurn()], [DECIDED_ELSEWHERE], "s1", undefined);
    expect(staleParked.map((t) => t.key)).toEqual([1]);
    // The SAME drop `OURS_IS_STALE` already made — staleParked names it, not a second turn.
    expect(live).toHaveLength(0);
    expect(shown).toHaveLength(0);
  });

  it("names nothing while the served row still agrees the run is paused", () => {
    const { staleParked, live } = mergeThread(
      [pausedTurn()], [STILL_PAUSED], "s1", undefined);
    expect(staleParked).toHaveLength(0);
    // The card is still this tab's own to show — the ordinary, un-superseded case.
    expect(live.map((t) => t.key)).toEqual([1]);
  });

  it("names nothing for a turn that is not paused, even if its row moved on", () => {
    const running: Turn = { ...pausedTurn(), state: "running", approvals: [] };
    const { staleParked } = mergeThread([running], [DECIDED_ELSEWHERE], "s1", undefined);
    expect(staleParked).toHaveLength(0);
  });

  it("names nothing when nothing served mentions this trace at all", () => {
    const { staleParked } = mergeThread([pausedTurn()], [], "s1", undefined);
    expect(staleParked).toHaveLength(0);
  });
});

describe("mergeThread's revived held plan", () => {
  const ASKED: Message = {
    id: 7, seq: 7, role: "user", status: "ok", trace_id: null,
    created_ms: 1_500, content: "plan the bike",
  } as Message;
  const HELD: Message = {
    id: 8, seq: 8, role: "assistant", status: "needs_spec", trace_id: "t-spec",
    created_ms: 2_000, content: "held for your plan",
  };
  const info = { state: "paused", trace_id: "t-spec", spec: { steps: [] } as never,
                 spec_prompt: "go?", asked_id: 7 };

  it("is stamped at the last served assistant row, not at the epoch", () => {
    const { shown } = mergeThread([], [ASKED, HELD], "s1", info);
    expect(shown).toHaveLength(1);
    expect(shown[0].startedMs).toBe(2_000);
  });

  it("finds its question by asked_id, because user rows never carry a trace_id", () => {
    const { shown } = mergeThread([], [ASKED, HELD], "s1", info);
    expect(shown[0].prompt).toBe("plan the bike");
  });

  // The stored thread is not read again while a turn is in flight, so `info` still says paused for the whole of the run Accept started.
  const answering = (extra: Partial<Turn> = {}): Turn => ({
    key: 3, startedMs: 3_000, session: "s1", prompt: "go?", output: "", trace: [], state: "running",
    approvals: [], spent: 0, steps: [], traceId: "t-after", replacesId: 7, ...extra,
  });

  it("steps aside the moment a turn that replaces its question is sent, accepted or changed", () => {
    const { shown } = mergeThread([answering()], [ASKED, HELD], "s1", info);
    expect(shown.map((t) => t.traceId)).toEqual(["t-after"]);
  });

  it("steps aside for an answer that is only queued, so a second Accept has no card to press", () => {
    const { shown } = mergeThread([answering({ state: "queued", traceId: undefined })], [ASKED, HELD], "s1", info);
    expect(shown.map((t) => t.state)).toEqual(["queued"]);
  });

  it("stays for a turn that replaces some other question", () => {
    const { shown } = mergeThread([answering({ replacesId: 2 })], [ASKED, HELD], "s1", info);
    expect(shown.map((t) => t.traceId)).toEqual(["t-after", "t-spec"]);
  });
});

/* A HELD PLAN, REJECTED. The Reject's cancel makes the server settle the pause bubble (`cancelled`,
 * with the sentence the cancel was sent with — the page's line when it said why) and drop the
 * conversation's `live`. These are the rows the page refetches then, and after any reload: the
 * local stopped turn and the revived card both give way to the stored row, so what the thread
 * says from here on is whatever the server stored, once. */
describe("mergeThread once a held plan is rejected", () => {
  const REJECTED = "Plan rejected. Nothing ran.";
  const ASKED = {
    id: 7, seq: 7, role: "user", status: "ok", trace_id: null,
    created_ms: 1_500, content: "plan the bike",
  } as Message;
  const STORED: Message = {
    id: 8, seq: 8, role: "assistant", status: "cancelled", trace_id: "t-spec",
    created_ms: 2_000, content: REJECTED,
  };
  const stoppedHere = (): Turn => ({
    key: 1, startedMs: 1_000, session: "s1", prompt: "plan the bike", output: REJECTED,
    trace: [], state: "stopped", approvals: [], spent: 0, steps: [], traceId: "t-spec",
  });

  it("the local turn that was rejected gives way to the stored line, which is shown once", () => {
    const { live, shown, messages } = mergeThread([stoppedHere()], [ASKED, STORED], "s1", undefined);
    expect(live).toHaveLength(0);
    expect(shown).toHaveLength(0);
    expect(messages.map((m) => m.content)).toEqual(["plan the bike", REJECTED]);
  });

  it("a plan revived after a reload is gone with the live run, and the stored line stays", () => {
    const { shown, messages } = mergeThread([], [ASKED, STORED], "s1", undefined);
    expect(shown).toHaveLength(0);
    expect(messages.filter((m) => m.role !== "user").map((m) => m.content)).toEqual([REJECTED]);
  });

  it("the card is still drawn from a stored pause that was never rejected (the control)", () => {
    const held: Message = { ...STORED, status: "needs_spec", content: "held for your plan" };
    const info = { state: "paused", trace_id: "t-spec", spec: { goal: "g" } as never,
                   spec_prompt: "go?", asked_id: 7 };
    const { shown } = mergeThread([], [ASKED, held], "s1", info);
    expect(shown.map((t) => t.traceId)).toEqual(["t-spec"]);
  });
});

/* A TURN THAT REPLACES A QUESTION draws the question itself: Retry on a failed turn, and Accept on a held plan, both send the same words again with `replaces`, and the stored
 * thread (not read again while the turn is in flight) still holds the question and the answer it had. The owner's message was drawn twice. */
describe("mergeThread when a turn replaces a question", () => {
  const user = (id: number, content: string): Message => ({ id, seq: id, role: "user", status: "ok", trace_id: null, created_ms: id * 100, content } as Message);
  const answer = (id: number, status: string, trace: string): Message => ({ id, seq: id, role: "assistant", status, trace_id: trace, created_ms: id * 100, content: `answer ${id}` });
  const again = (extra: Partial<Turn> = {}): Turn => ({
    key: 5, startedMs: 5_000, session: "s1", prompt: "plan the bike", output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
    traceId: "t-again", replacesId: 7, ...extra,
  });

  it("draws the question once after Retry: the failed turn's question and error give way to the turn that replaces them", () => {
    const { messages, shown } = mergeThread([again()], [user(7, "plan the bike"), answer(8, "error", "t-failed")], "s1", undefined);
    expect(messages).toEqual([]);
    expect(shown.map((t) => t.prompt)).toEqual(["plan the bike"]);
  });

  it("draws the question once after Accept on a held plan", () => {
    const info = { state: "paused", trace_id: "t-spec", spec: { steps: [] } as never, spec_prompt: "go?", asked_id: 7 };
    const { messages, shown } = mergeThread([again()], [user(7, "plan the bike"), answer(8, "needs_spec", "t-spec")], "s1", info);
    expect(messages).toEqual([]);
    expect(shown.map((t) => t.traceId)).toEqual(["t-again"]);
  });

  it("takes only that question and its own answer, and leaves the conversation around them", () => {
    const served = [user(1, "hello"), answer(2, "ok", "t-1"), user(7, "plan the bike"), answer(8, "error", "t-failed"), answer(9, "ok", "t-extra"), user(10, "and then")];
    const { messages } = mergeThread([again()], served, "s1", undefined);
    expect(messages.map((m) => m.id)).toEqual([1, 2, 10]);
  });

  it("draws a failed live turn once after its Retry: the turn that replaces it is the one drawn, and the old one is not drawn beside it", () => {
    const failed: Turn = { ...again({ replacesId: undefined }), key: 4, state: "failed", traceId: "t-failed", messageId: 7, output: "This model took too long to answer." };
    const retry = again({ key: 5, replacesId: 7, messageId: undefined });
    const { shown } = mergeThread([failed, retry], [], "s1", undefined);
    expect(shown.map((t) => t.key)).toEqual([5]);
    // THE CONTROL: with no Retry sent, the failed turn is drawn as it was.
    expect(mergeThread([failed], [], "s1", undefined).shown.map((t) => t.key)).toEqual([4]);
  });

  it("changes nothing for a turn that replaces nothing, or whose question is not in the thread (the control)", () => {
    const served = [user(7, "plan the bike"), answer(8, "error", "t-failed")];
    expect(mergeThread([again({ replacesId: undefined })], served, "s1", undefined).messages.map((m) => m.id)).toEqual([7, 8]);
    expect(mergeThread([again({ replacesId: 99 })], served, "s1", undefined).messages.map((m) => m.id)).toEqual([7, 8]);
  });
});

describe("mergeThread's steered messages", () => {
  const running = (extra: Partial<Turn> = {}): Turn => ({
    key: 1, startedMs: 1_000, session: "s1", prompt: "write the long one", output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
    traceId: "t-run", ...extra });
  const STEER_ROW: Message = { id: 7, seq: 7, role: "user", content: "also mention the arches", created_ms: 1_500, steer: "sent" } as Message;

  it("draws a message sent while the run went once: by the turn that holds it, not again by its stored row", () => {
    /* A tab reloaded mid-run is handed the row by the thread read and the message by the run's replayed `steered` frame: the stored row carried no trace id here. */
    const turn = running({ steers: [{ id: "m7", text: "also mention the arches", state: "sent", messageId: 7 }] });
    const { messages } = mergeThread([turn], [STEER_ROW], "s1", undefined);
    expect(messages.map((m) => m.id)).toEqual([]);
  });

  it("keeps the stored row when no turn holds the message (a run this tab does not hold)", () => {
    const { messages } = mergeThread([running()], [STEER_ROW], "s1", undefined);
    expect(messages.map((m) => m.id)).toEqual([7]);
  });
});

/* A reload mid-stream adopts the run, and the thread read before it ended holds the question with no answer after it. Once the adopted run ends, the question is
 * still the turn's to draw: it was drawn twice until the next load. */
describe("the question of an adopted run that has ended", () => {
  const ASKED: Message = { id: 4, seq: 4, role: "user", content: "Write a 500-word essay about tide pools.", created_ms: 1_000 };
  const turn = (state: Turn["state"]): Turn => ({
    key: 2, startedMs: 1_000, session: "s1", prompt: ASKED.content, output: "Tide pools are…", trace: [], state,
    approvals: [], spent: 0, steps: [], traceId: "t-essay",
  });

  it("is drawn once, by the turn, while it streams and after it ends", () => {
    for (const state of ["running", "done"] as const) {
      const { messages, shown } = mergeThread([turn(state)], [ASKED], "s1", undefined);
      expect(shown).toHaveLength(1);
      expect(messages.filter((m) => m.role === "user")).toHaveLength(0);
    }
  });

  it("is the stored row's once the thread holds the run's answer", () => {
    const answered: Message = { id: 5, seq: 5, role: "assistant", status: "ok", trace_id: "t-essay", content: "Tide pools are…", created_ms: 2_000 };
    const { messages } = mergeThread([turn("done")], [ASKED, answered], "s1", undefined);
    expect(messages.some((m) => m.id === 4)).toBe(false);
  });
});

/* THE SAME WORDS TWICE ARE TWO MESSAGES: a turn draws its own question, named by its row id, and a stored question with the same words is another
 * message (an earlier "yes", or a "yes" another tab sent behind this one), which the thread keeps. */
describe("a question with the same words as the turn's own", () => {
  const MINE: Message = { id: 4, seq: 4, role: "user", content: "yes", created_ms: 1_000 };
  const OTHER_TAB: Message = { id: 6, seq: 6, role: "user", content: "yes", created_ms: 1_500 };
  const turn = (extra: Partial<Turn> = {}): Turn => ({
    key: 2, startedMs: 1_000, session: "s1", prompt: "yes", output: "", trace: [], state: "running",
    approvals: [], spent: 0, steps: [], traceId: "t-mine", messageId: MINE.id, ...extra,
  });

  it("sent from another tab behind this turn is drawn, not hidden as this turn's", () => {
    const { messages } = mergeThread([turn()], [MINE, OTHER_TAB], "s1", undefined);
    expect(messages.map((m) => m.id)).toEqual([4, 6]);
  });

  it("is this turn's own only by its row id, while it streams and once its answer is stored", () => {
    expect(mergeThread([turn()], [MINE], "s1", undefined).messages).toHaveLength(0);
    const answered: Message = { id: 5, seq: 5, role: "assistant", status: "ok", trace_id: "t-mine", content: "Done.", created_ms: 2_000 };
    const earlier: Message = { id: 2, seq: 2, role: "user", content: "yes", created_ms: 500 };
    const { messages } = mergeThread([turn({ state: "done" })], [earlier, MINE, answered], "s1", undefined);
    expect(messages.map((m) => m.id)).toEqual([2]);
  });

  it("a turn told no row id is matched by its words, as before (a run adopted after a reload)", () => {
    expect(mergeThread([turn({ messageId: undefined })], [MINE], "s1", undefined).messages).toHaveLength(0);
  });
});
