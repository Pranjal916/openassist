/* Where a run went is what its calls RECORDED (`events.on_machine`), not what the provider is called.
 *
 * `ollama-local` can be re-pointed at another host through its approval card, and `custom` at a loopback server: the adapter's name
 * says nothing about either. The server sends `local` on a run row (true: every call stayed, false: one left, null: no call has said),
 * and a conversation that is running with no call recorded yet is `running`, neither lane.
 */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), runs: [] as Record<string, unknown>[] }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));

import Activity from "../src/surfaces/activity/Activity";
import { ranHere } from "../src/surfaces/chat/receiptFacts";
import { LiveMark } from "../src/surfaces/chat/SessionRow";

const RUN = (trace_id: string, over: Record<string, unknown>) => ({
  trace_id, status: "ok", model: "qwen2.5:7b", adapter: "provider:ollama-local", started_ts: 1_000, task: trace_id, raw_prompt: trace_id, ...over,
});

function draw() {
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
    if (path.startsWith("/approvals")) return Promise.resolve([]);
    if (path.startsWith("/runs")) return Promise.resolve({ items: mocks.runs, total: mocks.runs.length });
    if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });
    if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
    if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0 });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
  render(
    <MemoryRouter initialEntries={["/activity/runs"]}>
      <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
    </MemoryRouter>,
  );
}

describe("Activity's run rows", () => {
  it("say stayed or left from the recorded local, and nothing when no call said", async () => {
    mocks.runs = [
      RUN("t-left", { local: false, model: "model-left", started_ts: 3_000 }),
      RUN("t-stayed", { local: true, model: "model-stayed", adapter: "provider:custom", started_ts: 2_000 }),
      RUN("t-unsaid", { local: null, model: "model-unsaid", started_ts: 1_000 }),
    ];
    draw();
    const table = await screen.findByTestId("stream");
    const rows = within(table).getAllByRole("row").map((row) => row.textContent || "");
    const of = (model: string) => rows.find((text) => text.includes(model)) || "";
    /* The adapter reads local on the first and unsaid rows, and a loopback `custom` on the second: none of that decides. */
    expect(of("model-left")).toContain("model-left · left this machine");
    expect(of("model-stayed")).toContain("model-stayed · stayed on this machine");
    expect(of("model-unsaid")).toContain("model-unsaid");
    expect(of("model-unsaid")).not.toMatch(/stayed on this machine|left this machine/);
  });
});

describe("a running conversation's mark", () => {
  it("is neutral and says working while no call has recorded where it runs", () => {
    render(<LiveMark state="running" />);
    expect(screen.getByText("working")).toBeTruthy();
    expect(screen.queryByText("thinking on this machine")).toBeNull();
    expect(screen.queryByText("out to the cloud")).toBeNull();
  });
});

describe("where a turn's calls ran, by the receipt's rule", () => {
  const call = (extra: Record<string, unknown>) => ({ kind: "model_call", span_id: "m", provider: "ollama-local", cost: 0, ...extra });
  it("is unsaid until a call is recorded, Stayed only when every call recorded it, Left only when one recorded it, and never read off the provider", () => {
    expect(ranHere([])).toBeUndefined();
    expect(ranHere([call({ local: true })])).toBe(true);
    expect(ranHere([call({ local: false })])).toBe(false);
    expect(ranHere([call({ local: true }), call({ local: false, provider: "openai", span_id: "m2" })])).toBe(false);
  });

  it("leaves a call that recorded nothing unsaid: never Local, and not asserted Cloud (`core/util/stayed.py`)", () => {
    expect(ranHere([call({})])).toBeUndefined();
    expect(ranHere([call({ provider: "openai" })])).toBeUndefined();
    /* One call that left makes the run Cloud even beside an unrecorded one; one that is unrecorded keeps the others from saying Local. */
    expect(ranHere([call({ local: true }), call({ provider: "openai", span_id: "m2" })])).toBeUndefined();
    expect(ranHere([call({ local: false }), call({ provider: "openai", span_id: "m2" })])).toBe(false);
  });

  it("counts the calls of a background task a `spawn` started, by the same rule", () => {
    const spawn = (reach: Record<string, unknown>[]) => ({ kind: "tool_call", tool: "spawn", span_id: "s", reach });
    expect(ranHere([call({ local: true }), spawn([{ kind: "model_call", provider: "openai", span_id: "k" }])])).toBeUndefined();
    expect(ranHere([call({ local: true }), spawn([{ kind: "model_call", provider: "openai", local: false, span_id: "k" }])])).toBe(false);
  });

  it("carries the recorded `local: false` of a live span, which is what tells a call that left from one nobody measured", async () => {
    const { applySpan } = await import("../src/kernel/lib/tracesteps");
    const span = { kind: "model_call", span_id: "m", provider: "openai", ts: 1 };
    const step = (extra: Record<string, unknown>) => applySpan([], { ...span, ...extra } as never)[0];
    expect(step({ local: false })).toMatchObject({ local: false });
    expect(step({ local: true })).toMatchObject({ local: true });
    expect(step({})).not.toHaveProperty("local");
  });
});
