/* GROWTH THAT ARRIVES AFTER THE THREAD'S OWN COMMIT, said by the thing that grew. The thread follows new content, not every commit, so
 * height added later has to announce itself (`kernel/lib/threadGrowth.ts`): the lazy chart that replaces its code-block fallback in the
 * last answer, and the decision lines a reload reads back under it. A pinned reader is carried to the end of both; a reader who
 * scrolled up is not. jsdom lays nothing out, so the scroll box's geometry is scripted. */
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), geometry: { height: 600 } }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));
/* The chunk lands a moment after the page does (the module is loaded on first use, so the FIRST test in this file is the one that sees the
   delay): the thread has laid itself out and followed once before the figure makes the column taller, as it does on a page's first chart.
   The figure is what makes the column taller: its render is the moment the height changes. */
vi.mock("../src/kernel/ui/ChartFence", async () => {
  await new Promise((landed) => setTimeout(landed, 40));
  return { default: () => { mocks.geometry.height = 800; return <figure data-testid="chart-drawn">a chart</figure>; } };
});

import { ChartBlock } from "../src/kernel/ui/ChartBlock";
import { forgetHistory, DecisionRecords } from "../src/kernel/shell/decisionRecords";
import { THREAD_GREW } from "../src/kernel/lib/threadGrowth";
import { Thread } from "../src/surfaces/chat/Thread";

import type { Message } from "../src/kernel/lib/turntypes";

class Watcher { observe() {} disconnect() {} unobserve() {} }

beforeEach(() => {
  mocks.geometry.height = 600;
  Object.defineProperty(HTMLElement.prototype, "scrollHeight", { get: () => mocks.geometry.height, configurable: true });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { get: () => 500, configurable: true });
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockImplementation((path: string) => {
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

afterEach(() => {
  delete (HTMLElement.prototype as { scrollHeight?: number }).scrollHeight;
  delete (HTMLElement.prototype as { clientHeight?: number }).clientHeight;
});

const CHART = '```chart\n{"title":"t","shape":"line","unit":"count","x":["a"],"series":[{"label":"s","points":[1]}]}\n```';
const ASKED: Message = { id: 1, seq: 1, role: "user", content: "chart it", created_ms: 1_000 };
const ANSWER: Message = { id: 2, seq: 2, role: "assistant", content: CHART, created_ms: 2_000, status: "ok" };

function thread(pinned: boolean) {
  return render(
    <MemoryRouter>
      <Thread messages={[ASKED, ANSWER]} turns={[]} busy={false} onRetry={() => {}}
        onPinnedChange={() => {}} pinned={pinned} onSend={() => {}} />
    </MemoryRouter>);
}

describe("a chart in the last answer", () => {
  it("carries a pinned reader to the end of it, because the figure is taller than the block it replaced", async () => {
    thread(true);
    const box = screen.getByRole("log");
    expect(screen.queryByTestId("chart-drawn")).toBeNull();          // the code block is the fallback
    await waitFor(() => expect(box.scrollTop).toBe(600));            // and the thread followed the answer at that height

    await screen.findByTestId("chart-drawn");

    expect(mocks.geometry.height).toBe(800);                         // the figure landed and the column grew
    await waitFor(() => expect(box.scrollTop).toBe(800));            // and the thread followed it, though no commit of its own said so
  });

  it("leaves a reader who scrolled up where they are", async () => {
    thread(false);
    const box = screen.getByRole("log");
    box.scrollTop = 120;

    await screen.findByTestId("chart-drawn");

    expect(mocks.geometry.height).toBe(800);
    expect(box.scrollTop).toBe(120);
  });

  it("announces once it has drawn", async () => {
    const grew = vi.fn();
    document.addEventListener(THREAD_GREW, grew);       // it bubbles; a ref's listener would attach after a cached chart announced
    try {
      render(<ChartBlock body="{}" />);

      await screen.findByTestId("chart-drawn");

      expect(grew).toHaveBeenCalledTimes(1);
    } finally {
      document.removeEventListener(THREAD_GREW, grew);
    }
  });
});

describe("the decision lines a reload reads back", () => {
  it("announce when they land under the answer", async () => {
    forgetHistory();
    mocks.api.mockResolvedValue({
      items: [{ id: 6, trace_id: "t-1", tool: "bash", input_digest: "ls", decided_at: Date.now(), decision: "denied" }],
      total: 1, limit: 100, cursor: null,
    });
    const grew = vi.fn();
    render(<div ref={(el) => { el?.addEventListener(THREAD_GREW, grew); }}><DecisionRecords traceId="t-1" /></div>);
    expect(grew).not.toHaveBeenCalled();

    await waitFor(() => expect(screen.getByTestId("approval-record")).toBeTruthy());
    await waitFor(() => expect(grew).toHaveBeenCalled());
  });
});
