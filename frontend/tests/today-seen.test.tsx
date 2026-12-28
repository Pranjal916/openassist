/* Today reads the task runs this browser has not seen: from the mark it left when Today was last left, or a day back with none, and it
 * leaves a new mark when it is left. The mark is a timestamp in `localStorage`; a browser that cannot keep one looks back a day. */
import { act, render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Today from "../src/surfaces/today/Today";
import { FIRST_LOOK_MS, markSeen, SEEN_KEY, seenSince } from "../src/surfaces/today/words";

const NOON = new Date(2026, 10, 5, 13, 4).getTime();

let reads: Record<string, unknown>;
/** A task that delivers to Today, with one run since the mark: what makes a read worth marking. */
const WITH_A_RUN = { schedule: { jobs: [{ name: "fun_fact", authored: true, enabled: true, deliver: ["today"] }] },
  slept: { from_ms: 0, to_ms: 0, runs: [{ job: "fun_fact", trace_id: "t1", overnight: false, more: 2 }] },
  runs: { items: [{ trace_id: "t1", status: "ok", started_ts: NOON - 60_000, ended_ts: NOON - 30_000, output: "A fact.", cost: 0 }] } };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOON });
  window.localStorage.clear();
  reads = {
    approvals: [], paused: [], plugins: [{ name: "filesystem", title: "Filesystem", state: "installed" }], spaces: [], schedule: { jobs: [] }, runs: { items: [] }, summary: [],
    slept: { from_ms: 0, to_ms: 0, runs: [] }, ran: { total: 0 }, ledger: { cost: 0 }, levers: { settings: [] }, changes: { since: 0, changes: 0 },
    chain: { chain: [], answers_now: null }, models: { data: [] }, analyst: { state: "none", run: null, findings: [] }, strip: { items: [] }, account: {},
  };
  mocks.api.mockImplementation((path: string) => {
    const name = path === "/models" ? "models" : path.startsWith("/today/slept") ? "slept" : path.startsWith("/approvals?state=paused") ? "paused" : path.startsWith("/approvals") ? "approvals" : path.startsWith("/plugins") ? "plugins"
      : path.startsWith("/audit") ? "ran" : path.startsWith("/ledger") ? "ledger" : path.startsWith("/settings") ? "levers"
      : path.startsWith("/memory/changes") ? "changes" : path.startsWith("/spaces/summary") ? "summary" : path.startsWith("/spaces") ? "spaces"
      : path.startsWith("/account") ? "account" : path.startsWith("/today/strip") ? "strip" : path.startsWith("/analyst") ? "analyst" : path.startsWith("/schedule") ? "schedule" : path.startsWith("/runs") ? "runs" : "chain";
    return Promise.resolve(reads[name]);
  });
});
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); window.localStorage.clear(); });

const sleptAsked = (): string[] => mocks.api.mock.calls.map(([path]) => String(path)).filter((path) => path.startsWith("/today/slept"));

describe("the runs Today reads", () => {
  it("are those since the mark, or a day back with none, a mark in the future or not a number being none", () => {
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
    markSeen(NOON - 5_000);
    expect(seenSince(NOON)).toBe(NOON - 5_000);
    window.localStorage.setItem(SEEN_KEY, String(NOON + 60_000));
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
    window.localStorage.setItem(SEEN_KEY, "soon");
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
  });

  it("looks back a day when storage cannot be read, and never throws", () => {
    const read = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
    expect(() => markSeen(NOON)).not.toThrow();
    read.mockRestore(); write.mockRestore();
  });

  it("asks for the runs since the last visit, and a drawn read leaves the mark at the moment it began, which the next visit reads from", async () => {
    Object.assign(reads, WITH_A_RUN);
    markSeen(NOON - 7_200_000);
    const page = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    expect(sleptAsked()).toContain(`/today/slept?tz=owner&since=${NOON - 7_200_000}`);
    expect(page.getByTestId("brief-more").textContent, "the task's other runs are counted, not dropped").toBe("and 2 earlier runs");
    vi.setSystemTime(NOON + 60_000);
    page.unmount();
    expect(window.localStorage.getItem(SEEN_KEY), "the read's own moment, not the leaving's: a run that ended after it was never drawn").toBe(String(NOON));
    mocks.api.mockClear();
    render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    expect(sleptAsked()).toContain(`/today/slept?tz=owner&since=${NOON}`);
  });

  it("moves no mark over a read that drew nothing, failed, or was never on a visible page", async () => {
    markSeen(NOON - 7_200_000);
    const empty = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    empty.unmount();
    expect(window.localStorage.getItem(SEEN_KEY), "an empty read").toBe(String(NOON - 7_200_000));
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => (path.startsWith("/today/slept") ? Promise.reject(new Error("down")) : base(path)));
    const failed = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    failed.unmount();
    expect(window.localStorage.getItem(SEEN_KEY), "a failed read").toBe(String(NOON - 7_200_000));
    mocks.api.mockImplementation(base);
    Object.assign(reads, WITH_A_RUN);
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const background = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    background.unmount();
    state.mockRestore();
    expect(window.localStorage.getItem(SEEN_KEY), "a tab never shown").toBe(String(NOON - 7_200_000));
  });
});
