/* A report that lands as the parent finishes makes it write its answer again (`core/agent/turn.py`, `reports_taken`). The reader sees one answer: the first stays
 * until the new one starts, then the new one takes its place under a quiet line that says why. Never the two stacked, and never words gone with no word said. */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { applyFrame } from "../src/kernel/lib/chatframes";
import { turnSink } from "../src/kernel/lib/turnsink";
import { Thread } from "../src/surfaces/chat/Thread";
import type { Message, Turn } from "../src/kernel/lib/turntypes";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
  mocks.api.mockImplementation((path: string) => Promise.resolve(path.startsWith("/approvals?") ? { items: [], total: 0 } : []));
});

const ASKED: Message = { id: 1, seq: 1, role: "user", content: "check the three bikes", created_ms: 1_000 };
const FIRST = "Two bikes are fine; the third check is still running.";
const SECOND = "All three bikes are fine: the third reported back clean.";

describe("an answer written again with its tasks' reports", () => {
  it("keeps the first answer until the new one starts, then shows only the new one, under a quiet line", () => {
    let turns: Turn[] = [{ key: 1, session: "s1", prompt: "go on", output: "", trace: [], state: "running", approvals: [], spent: 0,
                           startedMs: 2_000, thinking: [], steps: [], traceId: "t1" }];
    const sink = { ...turnSink((update) => { turns = update(turns); }, 1), addCost: () => {}, rememberTrace: () => {} };
    const frame = (name: string, payload: unknown) => applyFrame(name, payload, sink);
    const word = (block: string, text: string) => frame("delta", { label: "answer", channel: "answer", block, text });
    const drawn = () => {
      const view = render(<MemoryRouter><Thread messages={[ASKED]} turns={turns} busy onRetry={() => {}} onSend={() => {}}
        pinned onPinnedChange={() => {}} /></MemoryRouter>);
      const text = view.container.textContent ?? "";
      view.unmount();
      return text;
    };

    word("b1", FIRST.slice(0, 20));
    word("b1", FIRST.slice(20));
    frame("reports_taken", { trace_id: "t1", tasks: ["t-kid"], answered: true, ts: 3 });
    expect(drawn(), "nothing new to read yet: the answer on screen stays").toContain(FIRST);
    expect(drawn()).not.toContain("Updated with task results");

    word("b2", SECOND.slice(0, 18));
    expect(turns[0]).toMatchObject({ output: SECOND.slice(0, 18), updated: true, rewrite: false });
    expect(turns[0]!.earlier ?? [], "the old answer is not kept beneath as narration").toEqual([]);
    word("b2", SECOND.slice(18));
    const live = drawn();
    expect(live).toContain(SECOND);
    expect(live).not.toContain(FIRST);
    expect(live).toContain("Updated with task results");

    // A tool call's narration is still kept on screen as before: only a rewrite replaces.
    word("b3", "Now saving the note.");
    expect(turns[0]).toMatchObject({ earlier: [SECOND], output: "Now saving the note." });
  });
});
