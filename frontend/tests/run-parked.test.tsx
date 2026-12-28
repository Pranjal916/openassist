/* A task's run says what it parked for the owner (docs/specs/park-resume.md, "What the card says"; the prototype's "Finished · 1 step parked for you"): the line is the run
 * read's own (`parked.line`, built from the sentinel's files, not from the run's own account), with the way to the card while one waits, and what the
 * sentinel refused the run is said in `--stop` whatever the model said about it. THE CONTROLS: no line for a run that parked nothing, no way to a card
 * once it was dealt with, and an amber line only while a card waits. */
import { act, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

import { RunOpened } from "../src/surfaces/chat/RunOpened";

const TRACE = "task-leg:nightly-1";
const NOW = Date.now();
const NONE = { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] };
const card = { id: "park-1", approval_id: 41, task: "nightly", run_trace: TRACE, plugin: "github", tool: "create_issue", wire_tool: "mcp__github__create_issue", action: "x", why: "y", rule: "r",
  sources: [], read_something: false, parked_ms: NOW, expires_ms: NOW + 1e6, age_ms: 0, state: "waiting", off_now: false, runnable: true, report: null };

function serve(run: Record<string, unknown>, cards: unknown[] = []) {
  mocks.api.mockImplementation((path: string) => {
    if (path === `/runs/${encodeURIComponent(TRACE)}`) return Promise.resolve({ trace_id: TRACE, status: "ok", job: "nightly", output: "done", conversation: null, ...run });
    if (path.endsWith("/trace")) return Promise.resolve({ contract: "trace/2", trace_id: TRACE, status: "ok", started_ts: 1, ended_ts: 2, model: "m", steps: [] });
    if (path === "/parked") return Promise.resolve({ version: 1, readable: true, says: "", waiting: cards.length, cards, recent: [], refused: NONE });
    return Promise.resolve([]);
  });
}
async function open() {
  render(<MemoryRouter><RunOpened traceId={TRACE} /></MemoryRouter>);
  await act(async () => {});
}
beforeEach(() => { mocks.api.mockReset(); });

describe("a task's run page", () => {
  it("says it finished with a step parked for the owner, amber, with the way to the card", async () => {
    serve({ parked: { open: 1, total: 1, line: "Finished · 1 step parked for you" } }, [card]);
    await open();
    const line = await screen.findByTestId("run-parked");
    expect(line.textContent).toContain("Finished · 1 step parked for you");
    expect(line.className).toContain("text-signal");
    expect(within(line).getByRole("link", { name: "See morning card" }).getAttribute("href")).toBe("/approvals?card=41");
  });

  it("says Finished · 1 card parked once it was dealt with, in no hue and with no way to a card", async () => {
    serve({ parked: { open: 0, total: 1, line: "Finished · 1 card parked" } });
    await open();
    const line = await screen.findByTestId("run-parked");
    expect(line.textContent).toBe("Finished · 1 card parked");
    expect(line.className).not.toContain("text-signal");
    expect(within(line).queryByRole("link")).toBeNull();
  });

  it("draws no line for a run that parked nothing", async () => {
    serve({ parked: { open: 0, total: 0, line: "" } });
    await open();
    await screen.findByRole("heading", { level: 2, name: "Waterfall" });
    expect(screen.queryByTestId("run-parked")).toBeNull();
  });

  it("says what the sentinel refused the run, in its own words, whatever the model said", async () => {
    serve({ parked: { open: 0, total: 0, line: "" }, output: "All done, nothing to report.",
      refused: { ...NONE, private: 1, count: 1, items: [{ ts_ms: NOW, task: "nightly", tool: "web_search", rule: "private-data", kind: "private", run_trace: TRACE, span_id: "s", why: "this search carries an SSN" }] } });
    await open();
    const note = await screen.findByTestId("refused-overnight");
    expect(note.textContent).toContain("Refused overnight, not parked: 1 search or page read that carried private data.");
    expect(note.className).not.toContain("text-signal");
  });
});
