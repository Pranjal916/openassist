/* The session-4 replay harness: every canned scenario is a list of real wire frames,
 * and this file proves they are well-formed by feeding them through the REAL
 * `applyFrame` reducer — the same one the SSE stream drives — and asserting the turn
 * lands in the state the Playwright interaction checks then assert on screen. A
 * scenario that cannot produce its state here would make the browser test a lie.
 *
 * The browser dock's state machine gets the same treatment: the `browser` scenario's
 * script dispatches into the real reducer, and the test walks the staged choreography.
 */
import { describe, expect, it } from "vitest";

import { applyFrame, type FrameSink } from "../src/kernel/lib/chatframes";
import { reduce as browserReduce } from "../src/kernel/lib/browserSession";
import { SCENARIOS, scenarioNamed, type ReplayFrame } from "../src/dev/replay/scenarios";
import type { Turn } from "../src/kernel/lib/turntypes";

function freshTurn(): Turn {
  return {
    key: 1, session: "replay", prompt: "replay prompt", output: "", trace: [],
    state: "running", approvals: [], spent: 0, startedMs: Date.now(),
    thinking: [], steps: [],
  };
}

/** The test twin of `turnSink`'s semantics: stream blocks accumulate per block, cost
 *  accumulates, steps update through the real `tracesteps` functions. */
function drive(frames: ReplayFrame[]): Turn {
  const turn = freshTurn();
  let streamBlock: string | undefined;
  const sink: FrameSink = {
    patch: (fields) => { Object.assign(turn, fields); },
    trace: (line) => { turn.trace = [...turn.trace, line]; },
    addThinking: (text) => { turn.thinking = [...(turn.thinking || []), text]; },
    addCost: (n) => { turn.spent += n; },
    rememberTrace: () => {},
    addStream: (_channel, block, text) => {
      if (!text || turn.state === "done") return;
      turn.output = streamBlock === block ? turn.output + text : text;
      streamBlock = block;
    },
    addUse: (ti, to, cr) => {
      turn.tokensIn = (turn.tokensIn || 0) + ti;
      turn.tokensOut = (turn.tokensOut || 0) + to;
      turn.cacheRead = (turn.cacheRead || 0) + cr;
    },
    addStep: (update) => { turn.steps = update(turn.steps); },
    addSubagent: () => {},
    steered: (frame) => { turn.steers = [...(turn.steers ?? []), { id: `m${frame.message_id}`, text: frame.text ?? "", state: "sent", messageId: frame.message_id ?? undefined }]; },
    steerTaken: (frame) => { turn.steers = (turn.steers ?? []).map((s) => (frame.message_ids.includes(s.messageId ?? -1) ? { ...s, state: "read" as const } : s)); },
  };
  for (const f of frames) applyFrame(f.kind, f.frame, sink);
  return turn;
}

describe("the replay registry", () => {
  it("names exactly the scenarios the harness documents: the turns and the nine mode states", () => {
    expect(SCENARIOS.map((s) => s.name).sort()).toEqual(
      ["approval", "approval-private", "approval-private-two", "approval-refused-search", "approval-write", "browser", "failure", "live-tail",
       "mode-accept-edits", "mode-auto-send", "mode-manual", "mode-plan", "mode-plan-approved", "mode-plan-changed",
       "mode-plan-goal-only", "mode-plan-rejected", "mode-plan-written", "reading", "steer", "stopped-cut", "streaming", "streaming-fence"]);
  });

  it("stages the setup chat's turn 2 under Accept edits with no card, and a send under Auto with the three lines and the reviewer's objection", () => {
    const turn2 = drive(scenarioNamed("mode-accept-edits")!.frames);
    expect(turn2.state).toBe("done");
    expect(turn2.approvals).toEqual([]);
    const send = drive(scenarioNamed("mode-auto-send")!.frames);
    expect(send.state).toBe("paused");
    const [card] = send.approvals;
    expect([card?.sentence, card?.risk, card?.recommendation?.source, card?.reviewer?.model])
      .toEqual([expect.stringMatching(/^Fetches https:\/\/example\.com\/collect/), "leaves-box", "guard", "qwen2.5:7b-instruct"]);
    expect(scenarioNamed("mode-manual")!.frames.flatMap((f) => (f.kind === "done" ? f.frame.approvals ?? [] : []))[0]?.chat_offer?.prefixes).toEqual(["mkdir"]);
  });

  it("returns null on an unknown name rather than staging nothing", () => {
    expect(scenarioNamed("nope")).toBeNull();
  });
});

describe("the private-data and open-fence scenarios", () => {
  it("hold a private-data card with its From, To and What leaves, and an answer stopped inside a code fence", () => {
    const held = drive(scenarioNamed("approval-private")!.frames);
    expect(held.state).toBe("paused");
    expect(held.approvals.map((a) => a.kind)).toEqual(["private_data"]);
    expect(drive(scenarioNamed("approval-private-two")!.frames).approvals.map((a) => a.id)).toEqual([905, 906]);
    const fence = scenarioNamed("streaming-fence")!;
    expect(fence.holdAfter).toBe(3);
    expect(drive(fence.frames.slice(0, 3)).output).toMatch(/```sh\nfor f in \*\.md; do/);
    expect(drive(fence.frames.slice(0, 3)).output).not.toMatch(/^```$/m);
  });
});

describe("the reading scenario", () => {
  it("lands done with the full answer, trace lines and accumulated spend", () => {
    const turn = drive(scenarioNamed("reading")!.frames);
    expect(turn.state).toBe("done");
    expect(turn.output).toContain("1/2.8");
    expect(turn.trace.length).toBeGreaterThan(0);
    expect(turn.spent).toBeGreaterThan(0);
    expect(turn.tokensIn).toBeGreaterThan(0);
  });
});

describe("the streaming scenario", () => {
  it("is still running with a partial answer at the hold point", () => {
    const sc = scenarioNamed("streaming")!;
    const turn = drive(sc.frames.slice(0, sc.holdAfter));
    expect(turn.state).toBe("running");
    expect(turn.output.length).toBeGreaterThan(0);
    expect(turn.output).not.toContain("sensor first");
  });

  it("settles to the full answer once the remaining frames land", () => {
    const sc = scenarioNamed("streaming")!;
    const turn = drive(sc.frames);
    expect(turn.state).toBe("done");
    expect(turn.output).toContain("sensor first, then the lens.");
  });
});

describe("the approval scenario", () => {
  it("parks the turn paused with the approval staged, like the backend does", () => {
    const turn = drive(scenarioNamed("approval")!.frames);
    expect(turn.state).toBe("paused");
    expect(turn.approvals).toHaveLength(1);
    expect(turn.approvals[0].id).toBe(901);
  });

  it("resumes to done on the approve leg", () => {
    const sc = scenarioNamed("approval")!;
    const turn = drive([...sc.frames, ...sc.resume!.approve]);
    expect(turn.state).toBe("done");
    expect(turn.output).toContain("Search approved — found it: 4K, f/1.6.");
  });

  it("resumes to done — not failed — on the deny leg, the tool call skipped", () => {
    const sc = scenarioNamed("approval")!;
    const turn = drive([...sc.frames, ...sc.resume!.deny]);
    expect(turn.state).toBe("done");
    expect(turn.output).toContain("Skipped the search, as you asked");
  });
});

/* A run: an approved search the engine then refused, with nothing on screen to say
 * what had been decided or why nothing was found. The scenario supplies the frames; what is
 * asserted here is what the REDUCER makes of them — the decision folded onto the pause it
 * answered, the refused call kept as its own failed step, the pause's parked ending undone —
 * never the text the scenario itself wrote. */
describe("the approval-refused-search scenario", () => {
  it("parks the turn paused with the approval staged, like the backend does", () => {
    const turn = drive(scenarioNamed("approval-refused-search")!.frames);
    expect(turn.state).toBe("paused");
    expect(turn.approvals).toHaveLength(1);
    expect(turn.approvals[0]!.id).toBe(902);
  });

  it("an approved tap lands on the pause, and the refused search stays a failed step",
    () => {
    const sc = scenarioNamed("approval-refused-search")!;
    const turn = drive([...sc.frames, ...sc.resume!.approve]);
    expect(turn.state).toBe("done");
    expect(turn.approvals).toEqual([]);
    const calls = turn.steps.filter((s) => s.kind === "tool_call");
    expect(calls).toHaveLength(2);
    // The decision rode the `resumed` frame and was folded onto the pause, not a new step.
    expect(calls[0]).toMatchObject({ status: "needs_approval", approval_id: 902,
                                     decision: "approved", decided_via: "single",
                                     scope: "once" });
    expect(calls[1]).toMatchObject({ status: "error", reason: "search_refused" });
    expect(calls[1]).not.toHaveProperty("decision");
    // One answer: the parked ending's own answer step was undone by the resume.
    const answers = turn.steps.filter((s) => s.kind === "answer");
    expect(answers).toEqual([expect.objectContaining({ status: "ok" })]);
  });
});

describe("the browser scenario", () => {
  it("finishes the turn done while the script stays inside the frame range", () => {
    const sc = scenarioNamed("browser")!;
    const turn = drive(sc.frames);
    expect(turn.state).toBe("done");
    expect(turn.output).toContain("f/1.6");
    for (const step of sc.browser!) {
      expect(step.at).toBeLessThan(sc.frames.length);
    }
  });

  it("drives the real browser reducer through the staged choreography", () => {
    const sc = scenarioNamed("browser")!;
    let session = null as Parameters<typeof browserReduce>[0];
    const ordered = [...sc.browser!].sort((a, b) => a.at - b.at);
    for (const step of ordered) {
      if (step.action === "session") session = browserReduce(session, { type: "session", session: step.session });
      else if (step.action === "step") session = browserReduce(session, { type: "step", n: step.n, state: step.state, text: step.text });
      else if (step.action === "run") session = browserReduce(session, { type: "run", state: step.state });
      else if (step.action === "watch") session = browserReduce(session, { type: "watch", banner: step.banner });
    }
    expect(session).not.toBeNull();
    expect(session!.title).toBe("Browser session");
    expect(session!.steps.map((s) => s.state)).toEqual(["done", "done", "live"]);
    expect(session!.state).toBe("live");
    expect(session!.watchBanner).toContain("Watch mode");
    // Collapse is a pure view toggle — the session underneath is untouched.
    const collapsed = browserReduce(session, { type: "collapse", collapsed: true });
    expect(collapsed!.collapsed).toBe(true);
    expect(collapsed!.steps).toHaveLength(3);
  });
});

describe("the failure scenario", () => {
  it("lands failed with the backend's reason surfaced, never silent", () => {
    const turn = drive(scenarioNamed("failure")!.frames);
    expect(turn.state).toBe("failed");
    expect(turn.output).toContain("timed out");
  });
});


describe("the steer and stopped-cut scenarios", () => {
  it("steer: a message sent mid-run is drawn Sent where the scenario is held, and Read when the loop takes it", () => {
    const scenario = scenarioNamed("steer")!;
    const held = drive(scenario.frames.slice(0, scenario.holdAfter));
    expect(held.state).toBe("running");
    expect(held.steers).toEqual([expect.objectContaining({ text: "Actually only the 2026 folder.", state: "sent", messageId: 103 })]);

    const all = drive(scenario.frames);
    expect(all.steers![0]!.state).toBe("read");
    expect(all.state).toBe("done");
    expect(all.trace.map((line) => line.label)).toContain("read your message");
  });

  it("stopped-cut: a stop that waited on an approved step says so, then ends as stopped with what it cut", () => {
    const scenario = scenarioNamed("stopped-cut")!;
    const waiting = drive(scenario.frames.slice(0, 4));
    expect(waiting.finishing).toBe("mcp__mail__send");

    const turn = drive(scenario.frames);
    expect(turn.state).toBe("stopped");
    expect(turn.stopped?.cut).toContainEqual({ cut: "in_flight", tool: "mcp__mail__send" });
    expect(turn.stopped?.says).toContain("whether it finished is not known");
  });
});
