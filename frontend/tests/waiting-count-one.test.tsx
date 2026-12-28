/* ONE COUNT EVERYWHERE: the cards waiting on the owner are the queue (`GET /approvals`) and the cards the owner denied whose run is still
 * paused (`GET /approvals?state=paused`): the rail's badge counts both, so the Approvals page's line and Activity's status line must say the same number.
 * Activity once counted the queue alone and read 3 where the rest read 4. The world is the real shapes of both reads on one stack. */
import { act, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Activity from "../src/surfaces/activity/Activity";
import Approvals from "../src/surfaces/approvals/Approvals";

const NOON = new Date(2026, 10, 7, 13, 0).getTime();

/** A card waiting, as `GET /approvals` serves it (the task cards of a stack). */
const pending = (id: number) => ({
  id, trace_id: `task-leg:${id}`, span_id: `call-${id}`, ns: "work", tool: "mcp__filesystem__write_file", rule: "plugin-ask", reason: "an Ask tool holds for you",
  requested_at: NOON - id * 1000, input_digest: "call write_file", preview: { kind: "tool_call", tool: "mcp__filesystem__write_file", action: "write_file(/mnt/docs/a.txt)\ncontent: hello" },
  risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
  kind: "plugin_tool", plugin: "filesystem", session_id: null, scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null,
});
/** A card the owner denied while the sentinel was down: decided, and its run still paused (`GET /approvals?state=paused`). */
const stuck = (id: number) => ({ ...pending(id), actionable: false, decided_at: NOON - 5000, decision: "denied", decided_by: "token:owner", scope: "once", decided_via: "single" });

function serve(queue: unknown[], paused: unknown[]) {
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/approvals?state=paused")) return Promise.resolve(paused);
    if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 25, cursor: null });
    if (path.startsWith("/approvals/grants")) return Promise.resolve({ grants: [] });
    if (path.startsWith("/approvals")) return Promise.resolve(queue);
    if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
    if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0, files: [] });
    if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0, by_model: [], by_task: [] });
    if (path.startsWith("/plugins")) return Promise.resolve([]);
    if (path.startsWith("/analyst")) return Promise.resolve({ state: "none", run: null, findings: [], counts: {}, failure: null, heartbeat_ms: null });
    return Promise.resolve({});
  });
}

async function draw(at: string) {
  render(
    <MemoryRouter initialEntries={[at]}>
      <Routes>
        <Route path="/activity/*" element={<Activity />} />
        <Route path="/approvals" element={<Approvals />} />
      </Routes>
    </MemoryRouter>);
  await act(async () => {});
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); });
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

describe("the count of what waits on the owner", () => {
  it("is 4 on Activity's status line and on Approvals when three cards wait and one denied run is still paused", async () => {
    serve([pending(1), pending(2), pending(3)], [stuck(4)]);
    await draw("/activity");
    expect(within(screen.getByRole("status", { name: "status" })).getByText("4", { selector: "b" }).parentElement?.textContent).toBe("4 waiting on you");
    document.body.innerHTML = "";
    await draw("/approvals");
    expect(screen.getByText("4 waiting on you")).toBeTruthy();
  });

  it("is only the queue when nothing is still paused, and counts a paused run alone when the queue is empty", async () => {
    serve([pending(1), pending(2)], []);
    await draw("/activity");
    expect(screen.getByRole("status", { name: "status" }).textContent).toMatch(/2 waiting on you/);
    document.body.innerHTML = "";
    serve([], [stuck(9)]);
    await draw("/activity");
    expect(screen.getByRole("status", { name: "status" }).textContent).toMatch(/1 waiting on you/);
  });
});
