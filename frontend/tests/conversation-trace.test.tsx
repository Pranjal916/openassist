/* The page at `/chat/<id>/trace`: turns in order from the wire shape of `GET /sessions/{id}/trace`,
 * every step drawn open, the margin, the not-found sentence, and both links that lead here. */
import { configure, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

configure({ asyncUtilTimeout: 30_000 });
vi.setConfig({ testTimeout: 60_000 });

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import Activity from "../src/surfaces/activity/Activity";
import Chat from "../src/surfaces/chat/Chat";
import { RunOpened } from "../src/surfaces/chat/RunOpened";
import TimelineBody from "../src/surfaces/chat/TimelineBody";

import type { ConversationCard, ConversationTrace, Trace, TraceStep } from "../src/contract/wire";

const call = (seq: number, model: string, kind: "model_call" | "model_skip" = "model_call") => ({
  ...(kind === "model_skip" ? { input_summary: JSON.stringify({ model, status: 503, reason: "overloaded" }) } : {}),
  seq, kind, ts: 1_000 + seq, span_id: `sp${seq}`, parent_id: null, provider: "p", model, tier: null,
  tokens_in: 10, tokens_out: 5, cache_read: 0, cost: 0, allowed: 1, latency_ms: 200, status: "ok",
}) as TraceStep;
const MEMORY = {
  seq: 2, kind: "memory", ts: 1_002, bytes: 40,
  items: [{ path: "memory/bike.md", line_no: 3, claim: "the bike is Comet", bytes: 40,
            reason: "hit", score: -1.5, terms: ["bike", "comet"] }],
} as TraceStep;
const TOOL: TraceStep = {
  seq: 4, kind: "tool_call", ts: 1_004, tool: "bash", span_id: "sp4", parent_id: null,
  input_summary: "ls", input: { command: "ls -la /srv" }, says: "one\ntwo\nthree\nfour\nfive\nsix",
  allowed: 1, latency_ms: 30, status: "ok", step: 1,
} as TraceStep;
const run = (id: string, model: string, steps: TraceStep[]): Trace => ({
  contract: "trace/2", trace_id: id, status: "ok", started_ts: 1_000, ended_ts: 2_000, model, steps,
});
const said = (id: number, content: string, trace: string | null = null) => ({
  message_id: id, kind: null, status: null, created_ms: Date.UTC(2026, 9, 1, 12, id), content, trace_id: trace,
});
const CARD = {
  id: 7, trace_id: "t-1", tool: "bash", rule: "shell-needs-a-tap", requested_at: 1_500,
  critic_verdict: "allow", critic_reason: "looks routine", decision: "approved", decided_at: 1_900,
  decided_by: "session:ab@127.0.0.1", decided_via: "single", scope: "once", decision_verified: true,
} as ConversationCard;

const TRACE: ConversationTrace = {
  session_id: "s1", title: "Bike talk", mode: "ask", head_id: 4, truncated: false,
  turns: [
    { n: 1, asked: said(1, "first question", "t-1"), answer: said(2, "first answer", "t-1"),
      run: run("t-1", "model-a", [MEMORY, call(3, "model-a"), TOOL]), followups: [], cards: [CARD] },
    { n: 2, asked: said(3, "second question", "t-2"), answer: said(4, "second answer", "t-2"),
      run: run("t-2", "model-b", [call(5, "model-a", "model_skip"), call(6, "model-b")]),
      followups: [], cards: [{ ...CARD, id: 8, trace_id: "t-2", decision_verified: false }] },
  ],
  totals: {
    turns: 2, states: { unknown: 0, running: 0, answered: 2, held: 1, stopped: 0, errored: 3 },
    taps_asked: 2, taps_given: 1, taps_denied: 0, closed_untapped: 0, unverified: 1, pending: 0,
    owner_wait_ms: 400, model_wait_ms: 600, members_tried: 2,
    tokens_in: 20, tokens_out: 10, cache_read: 0, cost: 0.5,
  },
  ledger: { runs: 2, cost: 0.5 },
};
const inRouter = (path: string, pattern: string, page: JSX.Element) => render(
  <MemoryRouter initialEntries={[path]}><Routes><Route path={pattern} element={page} /></Routes></MemoryRouter>);
const mount = (path = "/chat/s1/trace") => inRouter(path, "/chat/*", <Chat />);

describe("the conversation trace page", () => {
  it("reads the conversation's turns top to bottom, with the totals above", async () => {
    mocks.api.mockImplementation((path: string) => path === "/sessions/s1/trace"
      ? Promise.resolve(TRACE) : Promise.reject(new Error(`unexpected call: ${path}`)));
    mount();
    const turns = await screen.findAllByTestId("turn");
    expect(turns).toHaveLength(2);
    const text = turns.map((t) => t.textContent || "");
    expect(text[0]).toContain("first question");
    expect(text[0]).toContain("first answer");
    expect(text[1]).toContain("second question");
    // Inside a turn: the question, then the steps, then the answer.
    const first = text[0]!;
    expect(first.indexOf("first question")).toBeLessThan(first.indexOf("model ·"));
    expect(first.indexOf("model ·")).toBeLessThan(first.indexOf("first answer"));
    // The totals are four figures in the page's own face: the number, then the words under it, and none of them wraps a number across lines.
    const figures = screen.getByTestId("conversation-figures");
    expect(figures.children).toHaveLength(4);
    expect(figures.textContent).toContain("2 answered · 3 errored · 1 held");
    expect(figures.textContent).toContain("1 given");
    expect([...figures.querySelectorAll(".font-bold")].every((n) => n.className.includes("whitespace-nowrap"))).toBe(true);
    expect(figures.querySelector("[class*='font-mono']")).toBeNull();
    // A way back to the conversation above the title, and Export JSON beside it.
    expect(screen.getByRole("link", { name: /Back to chat/ }).getAttribute("href")).toBe("/chat/s1");
    expect(screen.getByRole("button", { name: /Export JSON/ })).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/trace");
  });

  it("puts the switch, the skip and the cards in the margin, a forged card unverified", async () => {
    mocks.api.mockResolvedValue(TRACE);
    mount();
    const [one, two] = await screen.findAllByTestId("turn");
    expect(within(one!).queryByTestId("margin-switch")).toBeNull();
    expect(within(two!).getByTestId("margin-switch").textContent).toBe("switched to model-b");
    expect(within(two!).getByTestId("margin-skip").textContent).toContain("skipped model-a · 503 · overloaded");
    expect(within(two!).getByTestId("margin-skip").textContent).not.toContain("{");
    const decided = within(one!).getByTestId("margin-card").textContent!;
    expect(decided).toContain("shell-needs-a-tap");
    expect(decided).toContain("you");
    expect(decided).toContain("critic · allow");
    const forged = within(two!).getByTestId("margin-card").textContent!;
    expect(forged).toContain("unverified");
    expect(forged).not.toContain("you");
  });

  it("says so when there is no such conversation", async () => {
    mocks.api.mockRejectedValue(new ApiError(404, "no such session"));
    mount("/chat/gone/trace");
    expect(await screen.findByText("No such conversation.")).toBeTruthy();
  });
});

describe("unfolded", () => {
  const steps = [MEMORY, TOOL];

  it("opens memory's claims with score and terms, and nothing else", () => {
    render(<MemoryRouter><TimelineBody steps={steps} traceId="t-1" live={false} unfolded /></MemoryRouter>);
    const rows = screen.getByTestId("timeline-steps");
    expect(rows.textContent).toContain("the bike is Comet");
    expect(rows.textContent).toContain("matched bike, comet");
    expect(rows.textContent).toContain("-1.5");
    // Only memory opens: a tool's parameters and output stay behind their own buttons.
    expect(screen.queryByTestId("step-input")).toBeNull();
    expect(screen.getByTestId("step-output").textContent).not.toContain("six");
  });

  it("leaves every row folded for a caller that does not ask", () => {
    render(<MemoryRouter><TimelineBody steps={steps} traceId="t-1" live={false} /></MemoryRouter>);
    const rows = screen.getByTestId("timeline-steps");
    expect(rows.textContent).not.toContain("the bike is Comet");
    expect(screen.queryByTestId("step-input")).toBeNull();
    expect(screen.getByTestId("step-output").textContent).not.toContain("six");
  });
});

describe("the links to the page", () => {
  it("RunOpened draws no link to /chat/<id>/trace: the conversation's trace is the head's Trace link", async () => {
    mocks.api.mockImplementation((path: string) => path.startsWith("/runs/")
      ? Promise.resolve({ trace_id: "t1", status: "ok", tree: [], conversation: { id: "s1", title: "x" } })
      : Promise.resolve([]));
    render(<MemoryRouter><RunOpened traceId="t1" /></MemoryRouter>);
    await screen.findByTestId("back-to-chat");
    expect(screen.queryByRole("link", { name: /All turns of this conversation/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /step by step/ })).toBeNull();
  });

  it("an Activity row of a conversation opens /chat/<id>/trace, a held card stays in the thread", async () => {
    const answers: [string, unknown][] = [
      ["/approvals?state=history", { items: [], total: 0, limit: 0, cursor: null }],
      ["/approvals", [{ id: 9, tool: "bash", trace_id: "t2", requested_at: 1_500, decided_at: null,
                       preview: { action: "rm x" } }]], ["/events", { events: [], total: 0 }], ["/audit", { lines: [], total: 0 }],
      ["/runs", { items: [
        { trace_id: "t1", conversation_id: "s1", status: "ok", model: "m", task: "hi", started_ts: 1_000, cost: 0 },
        { trace_id: "t2", conversation_id: "s2", status: "needs_approval", model: "m", task: "go", started_ts: 1_600, cost: 0 },
      ], total: 2 }],
      ["/ledger", { cost: 0, runs: 1 }],
    ];
    mocks.api.mockImplementation((path: string) => {
      const hit = answers.find(([prefix]) => path.startsWith(prefix));
      return hit ? Promise.resolve(hit[1]) : Promise.reject(new Error(`unexpected call: ${path}`));
    });
    inRouter("/activity/runs", "/activity/*", <Activity />);
    await screen.findByTestId("stream");
    await waitFor(() => {
      const hrefs = [...document.querySelectorAll("a")].map((a) => a.getAttribute("href"));
      expect(hrefs).toContain("/chat/s1/trace");
      // The undecided card can only be tapped in the thread: its rows must not strand it.
      expect(hrefs).toContain("/chat/s2");
      expect(hrefs).not.toContain("/chat/s2/trace");
    });
  });
});
