/* The wait before the first word while the loop writes a checkpoint of the conversation has a name on the screen: a `compacting` frame sets it, its end clears it, and the thread draws
 * one quiet line under the running turn for as long as it lasts. */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { applyFrame, type FrameSink } from "../src/kernel/lib/chatframes";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { Thread } from "../src/surfaces/chat/Thread";

import type { Turn } from "../src/kernel/lib/turntypes";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockImplementation((path: string) => {
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

function turn(extra: Partial<Turn> = {}): Turn {
  return {
    key: 1, startedMs: 1_000, session: "s1", prompt: "go on", output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [], traceId: "t-run", ...extra,
  };
}

function thread(turns: Turn[]) {
  return render(
    <TurnProvider>
      <MemoryRouter>
        <Thread messages={[]} turns={turns} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>
    </TurnProvider>);
}

describe("the compacting frame", () => {
  it("starts and ends the turn's compacting state, and is no waiting-for-a-model line", () => {
    const patches: Partial<Turn>[] = [];
    const sink = { patch: (fields: Partial<Turn>) => patches.push(fields), trace: () => {} } as unknown as FrameSink;
    applyFrame("compacting", { trace_id: "t-run", done: false, ts: 1 }, sink);
    applyFrame("compacting", { trace_id: "t-run", done: true, ts: 2 }, sink);
    expect(patches.filter((fields) => "compacting" in fields).map((fields) => fields.compacting)).toEqual([true, false]);
  });

  it("ends the summary's own working line, and a summary past its budget says what stood in for it", () => {
    const patches: Partial<Turn>[] = [];
    const steps: { label: string; detail?: string }[] = [];
    const sink = { patch: (fields: Partial<Turn>) => patches.push(fields), trace: (step: { label: string; detail?: string }) => steps.push(step) } as unknown as FrameSink;
    applyFrame("compacting", { trace_id: "t-run", done: false, ts: 1, on_machine: true, budget_s: 180 }, sink);
    expect(patches.at(-1)).toMatchObject({ compacting: true, compactingLocal: true, compactTrimmed: false });
    applyFrame("compacting", { trace_id: "t-run", done: true, ts: 2, trimmed: true }, sink);
    expect(patches.at(-1)).toEqual({ compacting: false, busyWith: undefined, compactTrimmed: true });
    expect("busyWith" in patches.at(-1)!).toBe(true);
    expect(steps).toEqual([{ label: "trimmed older steps", detail: "the summary took too long" }]);
  });
});

describe("the thread while the conversation is being compacted", () => {
  it("says so under the running turn, and says nothing once it is over", () => {
    const { rerender } = thread([turn({ compacting: true, compactingLocal: true, compactingSince: Date.now() - 80_000 })]);
    expect(screen.getByTestId("compacting").textContent).toBe("Summarising the chat to fit (local model, 1m 20s)…");
    rerender(
      <TurnProvider><MemoryRouter>
        <Thread messages={[]} turns={[turn({ compacting: false })]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter></TurnProvider>);
    expect(screen.queryByTestId("compacting")).toBeNull();
  });

  it("says the older steps were trimmed when the summary ran past its budget, while the turn goes on", () => {
    thread([turn({ compacting: false, compactTrimmed: true })]);
    expect(screen.getByTestId("compacting").textContent).toBe("Summary took too long; trimmed older steps instead");
  });

  it("draws nothing for a turn that already ended, whatever it last said", () => {
    thread([turn({ compacting: true, state: "done", output: "all done" })]);
    expect(screen.queryByTestId("compacting")).toBeNull();
  });
});
