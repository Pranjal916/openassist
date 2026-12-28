/* A tab that adopted a live run, lost its stream and could not rejoin it used to show the bubble spinning for ever, and the
 * thread was never read again (it is not refetched under a running turn, and the revision it then waits on had not moved).
 * Now the turn ends as failed once the attempts run out, and the thread is read once more, which finds the answer if the run
 * ended in the meantime. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), follow: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  follow: mocks.follow,
}));

import { TurnProvider } from "../src/kernel/lib/TurnStore";
import Chat from "../src/surfaces/chat/Chat";

class Watcher { observe() {} disconnect() {} unobserve() {} }

const AT = new Date(2026, 10, 7, 11, 6).getTime();
const ASKED = { id: 1, seq: 1, role: "user", content: "what is the bike called", created_ms: AT - 30_000 };
const RUNNING = { id: "s1", title: "The bike", tree: [], head_id: 1, cost: {}, updated_ms: AT, messages: [ASKED],
                  live: { state: "running", trace_id: "t-run" } };
const ANSWERED = { ...RUNNING, head_id: 2, live: null,
                   messages: [ASKED, { id: 2, seq: 2, role: "assistant", content: "The bike is Nimbus.", created_ms: AT, status: "ok", trace_id: "t-run", work: [] }] };

let reads = 0;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  vi.stubGlobal("ResizeObserver", Watcher);
  localStorage.clear();
  reads = 0;
  mocks.api.mockReset();
  mocks.follow.mockReset();
  mocks.follow.mockRejectedValue(new Error("the connection reset"));
  mocks.api.mockImplementation((path: string) => {
    if (path === "/sessions/s1") { reads += 1; return Promise.resolve(reads === 1 ? RUNNING : ANSWERED); }
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/approvals")) return Promise.resolve([]);
    return Promise.resolve({});
  });
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("a run this tab adopted and could not rejoin", () => {
  it("ends the turn and reads the thread again, and shows the answer the run left behind", async () => {
    render(
      <TurnProvider>
        <MemoryRouter initialEntries={["/chat/s1"]}>
          <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
        </MemoryRouter>
      </TurnProvider>);
    await act(async () => { await vi.dynamicImportSettled(); await vi.advanceTimersByTimeAsync(10); });
    expect(screen.queryByText("The bike is Nimbus.")).toBeNull();
    expect(reads).toBe(1);

    await act(async () => { await vi.advanceTimersByTimeAsync(130_000); });
    await act(async () => { await vi.dynamicImportSettled(); await vi.advanceTimersByTimeAsync(100); });
    expect(reads).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("The bike is Nimbus.")).toBeTruthy();
    expect(screen.queryByTestId("failed-turn")).toBeNull();
  });
});
