/* The agents roster (Settings › Security) shows the principals and has no lever on them.
 *
 * THE WALL: neither the roster nor a detail page renders a switch, a checkbox or any button.
 * A card is a link to its page; a change to an agent has no control to be made from. The
 * heading's count is the response's, not a constant.
 * (The analyst's Run button queues a job and changes no agent; `roster-analyst.test.tsx` holds it.)
 * THE CONTROLS: "Every crossing" goes to the decisions, a card goes to its agent, and the
 * detail's "All agents" goes back to the roster.
 */
import { act, cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), rev: "", counts: {} as Record<string, number> }));

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => mocks.rev,
  /* The stream's counts are the number every screen shows for what waits on the owner; a test sets them. */
  useStream: () => ({ identity: null, counts: mocks.counts, revisions: {}, link: "live", staleBuild: false }),
}));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));

import Agents from "../src/surfaces/settings/roster/Roster";
import { deferred } from "./fixtures/deferred";

/** What Settings does with the address: the segment after `/settings/security/` names an agent. */
function Here() {
  return <Agents name={useLocation().pathname.split("/")[3]} />;
}

const base = {
  never: "do the thing", kind: "box", box: null, job: null, scope: null, lane: null,
  thinks: true, taint: null, state: "idle", last_run: null, tokens_today: null, cost_today: null,
  reaches: { network: null, files: null, door: null }, route: "chat once", runs_in: "somewhere",
};
const TIERS = { T0: "you", T1: "trusted code", T3: "your turn" };

/** The door's last audit-chain check as `/agents` serves it; a test sets it before it opens the page. */
let chain: { checked_ms: number; breaks: string[]; alert: string } | null = null;

function roster(names: string[]) {
  return {
    count: names.length, tiers: TIERS,
    door: { routes: ["POST /chat"], decisions_today: 12, chain },
    principals: names.map((name) => ({
      ...base, name, title: `Agent ${name}`, role: `${name} does its work.`,
      tier: name === "sentinel" ? "T1" : "T3",
    })),
  };
}

/* Every route the page reads is a deferred, released under act before this returns, so
 * the tests assert on a drawn page synchronously. A refetch (`again`) is released the
 * same way. */
async function open(path: string, names: string[], waiting = 0,
                    over: Record<string, Record<string, unknown>> = {}, runsFail = false,
                    scheduleFail = false, counts: Record<string, number> = {}) {
  mocks.api.mockReset();
  mocks.rev = "";
  mocks.counts = counts;
  const d = { agents: deferred(), runs: deferred(), schedule: deferred() };
  const routes = { "/agents": d.agents, "/runs": d.runs, "/schedule": d.schedule } as
    Record<string, ReturnType<typeof deferred>>;
  mocks.api.mockImplementation((p: string) =>
    routes[p]?.promise ?? Promise.reject(new Error(`unexpected call: ${p}`)));
  const ui = () => (
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/settings/security/*" element={<Here />} />
        <Route path="/activity/*" element={<p>activity screen</p>} />
      </Routes>
    </MemoryRouter>
  );
  const view = render(ui());
  await act(async () => {
    const r = roster(names);
    d.agents.resolve({ ...r, principals: r.principals.map((x) => ({ ...x, ...over[x.name] })) });
    if (runsFail) d.runs.reject(new Error("runs down"));
    else d.runs.resolve({ items: [], states: { waiting } });
    if (scheduleFail) d.schedule.reject(new Error("schedule down"));
    else d.schedule.resolve({ history: [] });
  });
  return {
    ...view,
    again: () => act(async () => { mocks.rev = `${mocks.rev}x`; view.rerender(ui()); }),
  };
}

/** After a good first read, make one path fail and refetch as the event stream would. */
async function failLater(view: { again: () => Promise<void> }, path: string) {
  const good = mocks.api.getMockImplementation()!;
  mocks.api.mockImplementation((p: string) =>
    p === path ? Promise.reject(new Error("down")) : good(p));
  await view.again();
}

const NO_LEVERS = ["switch", "checkbox", "button", "radio", "textbox"] as const;
function expectNoLevers() {
  for (const role of NO_LEVERS) expect(screen.queryAllByRole(role)).toEqual([]);
  expect(document.querySelectorAll("input, select, textarea, [contenteditable]").length).toBe(0);
}

describe("the Agents roster", () => {
  it("renders no control that changes an agent", async () => {
    await open("/settings/security", ["session", "critic", "sentinel"]);
    screen.getByRole("link", { name: "Agent session" });
    expectNoLevers();
  });

  it("says nothing in a developer's words: no tier code, route, token count, wire route or badge footnote", async () => {
    await open("/settings/security", ["session", "critic", "sentinel"], 0, { critic: { route: "verdict", tokens_today: 1234 } });
    const text = document.body.textContent ?? "";
    for (const word of ["T0", "T1", "T3", "POST /", "verdict", "tok", "tier", "taint", "How a badge is earned", "deterministic", "typed routes", "Tiers"]) {
      expect(text, `"${word}" is not on the page`).not.toContain(word);
    }
    const card = screen.getByRole("link", { name: "Agent critic" });
    expect(["Reach", "Model", "Keys", "Network"].map((label) => within(card).getByText(label).textContent)).toEqual(["Reach", "Model", "Keys", "Network"]);
    expect(within(card).getByText("None", { selector: "dd" }), "an agent holds no key").toBeTruthy();
  });

  it("says what an agent may reach in words: ro and rw are read only and read and write", async () => {
    await open("/settings/security", ["session", "curator", "sentinel"], 0, { curator: { reaches: { network: "none", files: "memory ro · its day note rw", door: "chat" } } });
    const card = screen.getByRole("link", { name: "Agent curator" });
    expect(card.textContent).toContain("memory read only · its day note read and write");
    expect(card.textContent).not.toMatch(/\bro\b|\brw\b/);
  });

  it("counts the agents the response names, and no more", async () => {
    await open("/settings/security", ["session", "critic", "sentinel"]);
    expect(screen.getByRole("heading", { name: "Three agents work for you." })).toBeTruthy();
  });

  it("follows the response when the count changes", async () => {
    const view = await open("/settings/security", ["session", "sentinel"]);
    expect(screen.getByRole("heading", { name: "Two agents work for you." })).toBeTruthy();
    view.unmount();
    await open("/settings/security", ["session", "curator", "scheduler", "analyst", "critic", "sentinel"]);
    expect(screen.getByRole("heading", { name: "Six agents work for you." })).toBeTruthy();
  });

  it("stacks the door over the cards and goes two across by the column's width, not the window's", async () => {
    await open("/settings/security", ["session", "critic", "sentinel"]);
    const roster = document.querySelector("[data-spec='agents.door']") as HTMLElement;
    expect(roster.firstElementChild?.textContent).toContain("The safety check");
    expect(roster.querySelector("a[href='/advanced/agents/session']")?.parentElement?.className)
      .toContain("@2xl:grid-cols-2");
    expect(roster.closest("section")?.className).toContain("@container");
    // The sentinel is the door, so it has no card of its own in the grid.
    expect(roster.querySelectorAll("a[aria-label='Agent sentinel']").length).toBe(0);
  });

  it("draws no card for a role the response does not name", async () => {
    await open("/settings/security", ["session", "sentinel"]);
    screen.getByRole("link", { name: "Agent session" });
    expect(screen.queryByRole("link", { name: /analyst/i })).toBeNull();
    expect(document.querySelector("[data-spec='agents.door']")).not.toBeNull();
  });

  it("says no model on a card with no model, and a dash for what the server could not source", async () => {
    await open("/settings/security", ["session", "scheduler", "sentinel"], 0, { scheduler: { thinks: false } });
    const card = screen.getByRole("link", { name: "Agent scheduler" });
    expect(within(card).getByText("Not a model")).toBeTruthy();
    expect(card.textContent).toContain("—");
    const other = screen.getByRole("link", { name: "Agent session" });
    expect(within(other).queryByText("Not a model")).toBeNull();
  });

  it("says between runs for an idle principal and on duty for a working one", async () => {
    await open("/settings/security", ["session", "critic", "curator", "sentinel"], 0,
         { critic: { state: "working" } });
    const critic = screen.getByRole("link", { name: "Agent critic" });
    expect(within(critic).getByText("on duty")).toBeTruthy();
    expect(within(screen.getByRole("link", { name: "Agent curator" })).getByText("between runs")).toBeTruthy();
    expect(within(screen.getByRole("link", { name: "Agent session" })).getByText("idle")).toBeTruthy();
  });

  it("draws the safety check's waiting count as a dash until the stream has said, and the agent's own state as nothing when the runs read failed", async () => {
    await open("/settings/security", ["session", "sentinel"], 0, {}, true);
    const card = screen.getByRole("link", { name: "Agent session" });
    expect(mocks.api).toHaveBeenCalledWith("/runs");
    const you = screen.getByText("every card comes to you").parentElement;
    expect(you?.textContent).not.toContain("waiting");
    expect(you?.textContent).toContain("—");
    expect(within(card).queryByText("waiting on your card")).toBeNull();
  });

  it("says the number every other screen says for what waits on you: the stream's cards, not the runs that are stopped", async () => {
    // Two runs read as stopped, and no card waiting anywhere: the old card said "2 waiting" here while Approvals, Today and the badge said none.
    await open("/settings/security", ["session", "sentinel"], 2, {}, false, false, { approvals: 0 });
    expect(screen.queryByText("2 waiting")).toBeNull();
    expect(screen.getByText("0 waiting")).toBeTruthy();
    expect(within(screen.getByRole("link", { name: "Agent session" })).getByText("waiting on your card")).toBeTruthy();
  });

  it("holds the session on your card when the runs read has one waiting, and counts the cards by the stream", async () => {
    await open("/settings/security", ["session", "sentinel"], 2, {}, false, false, { approvals: 3 });
    const card = screen.getByRole("link", { name: "Agent session" });
    expect(within(card).getByText("waiting on your card")).toBeTruthy();
    expect(screen.getByText("3 waiting")).toBeTruthy();
  });

  it("drops the agent's waiting state when a later runs read fails after a good one, and keeps the stream's count of cards", async () => {
    const view = await open("/settings/security", ["session", "sentinel"], 2, {}, false, false, { approvals: 1 });
    expect(screen.getByText("1 waiting")).toBeTruthy();
    await failLater(view, "/runs");
    expect(screen.getByText("1 waiting")).toBeTruthy();
    expect(within(screen.getByRole("link", { name: "Agent session" })).queryByText("waiting on your card")).toBeNull();
  });

  it("says the audit check as an age with its clock time in the title, and says an old one is overdue instead of verified", async () => {
    const NOW = new Date(2026, 10, 7, 3, 0).getTime();
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
    try {
      chain = { checked_ms: NOW - 14 * 3_600_000, breaks: [], alert: "unset" };
      await open("/settings/security", ["session", "sentinel"]);
      expect(screen.getByText("14h ago").getAttribute("title")).toMatch(/^Last checked /);
      expect(screen.getByText("audit log verified")).toBeTruthy();
      cleanup();
      chain = { checked_ms: NOW - 50 * 3_600_000, breaks: [], alert: "unset" };
      await open("/settings/security", ["session", "sentinel"]);
      expect(screen.getByText("2d ago")).toBeTruthy();
      expect(screen.getByText("audit check is overdue")).toBeTruthy();
      expect(screen.queryByText("audit log verified")).toBeNull();
      cleanup();
      chain = { checked_ms: NOW - 3_600_000, breaks: ["a", "b"], alert: "sent" };
      await open("/settings/security", ["session", "sentinel"]);
      expect(screen.getByText("audit log broken · 2")).toBeTruthy();
    } finally {
      chain = null;
      vi.useRealTimers();
    }
  });

  it("every crossing links to the calls, and a card to its agent", async () => {
    await open("/settings/security", ["session", "sentinel"]);
    const crossing = screen.getByRole("link", { name: /every crossing/i });
    expect(crossing.getAttribute("href")).toBe("/activity");
    expect(screen.getByRole("link", { name: "Agent session" }).getAttribute("href"))
      .toBe("/advanced/agents/session");
  });
});

describe("an agent's page", () => {
  it("renders no control that changes the agent", async () => {
    await open("/settings/security/session", ["session", "sentinel"]);
    screen.getByRole("heading", { name: "Agent session" });
    expectNoLevers();
    expect(document.querySelector("[data-spec='agents.reach']")).not.toBeNull();
    expect(document.querySelector("[data-spec='agents.badge']")).not.toBeNull();
  });

  it("goes back to the roster, not to General, and links to its crossings", async () => {
    await open("/settings/security/session", ["session", "sentinel"]);
    screen.getByRole("heading", { name: "Agent session" });
    expect(screen.getByRole("link", { name: /all agents/i }).getAttribute("href"))
      .toBe("/advanced/agents");
    expect(screen.getByRole("link", { name: /its crossings/i }).getAttribute("href"))
      .toBe("/activity");
  });

  it("goes back to all agents from a page that names no such agent", async () => {
    await open("/settings/security/analyst", ["session", "sentinel"]);
    const back = screen.getByRole("link", { name: /all agents/i });
    expect(back.getAttribute("href")).toBe("/advanced/agents");
  });

  it("tells a failed read, a missing source and an empty history apart", async () => {
    await open("/settings/security/curator", ["session", "curator", "critic", "sentinel"], 0,
         { curator: { job: "curate" } }, false, true);
    expect(screen.getByText("Could not read this one's history.")).toBeTruthy();
  });

  it("says a principal with no run source keeps no history", async () => {
    await open("/settings/security/critic", ["session", "critic", "sentinel"]);
    expect(screen.getByText("This screen does not read a history for this one yet.")).toBeTruthy();
  });

  it("shows the failure, not the old rows, when a later history read fails", async () => {
    const view = await open("/settings/security/curator", ["session", "curator", "sentinel"], 0,
                      { curator: { job: "curate" } });
    screen.getByText("Recently");
    expect(screen.queryByText("Reading…")).toBeNull();
    const good = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((p: string) => p === "/schedule" ? Promise.resolve({
      history: [{ job: "curate", started_ts: 1760000000, status: "ok" }] }) : good(p));
    await view.again();
    expect(screen.getByText("ok")).toBeTruthy();
    await failLater(view, "/schedule");
    expect(screen.getByText("Could not read this one's history.")).toBeTruthy();
  });

  it("draws the failure when a later roster read fails on a detail page", async () => {
    const view = await open("/settings/security/session", ["session", "sentinel"]);
    screen.getByRole("heading", { name: "Agent session" });
    await failLater(view, "/agents");
    expect(screen.queryByRole("heading", { name: "Agent session" })).toBeNull();
  });

  it("draws no line under Recently when the source answered with nothing, as the page does", async () => {
    await open("/settings/security/curator", ["session", "curator", "sentinel"], 0, { curator: { job: "curate" } });
    screen.getByText("Recently");
    expect(screen.queryByText("Reading…")).toBeNull();
    const badge = document.querySelector("[data-spec='agents.badge']")!;
    expect(badge.textContent).not.toContain("Nothing is recorded");
    expect(badge.querySelector("ul, p")).toBeNull();
  });

  it("prints the badge's equation with its equals sign and a dash for no tokens today", async () => {
    await open("/settings/security/session", ["session", "sentinel"], 0, { session: { tokens_today: 0, cost_today: 0 } });
    screen.getByRole("heading", { name: "Agent session" });
    const badge = document.querySelector("[data-spec='agents.badge']")!;
    const eq = within(badge as HTMLElement).getByText("=");
    expect(eq.getAttribute("aria-hidden")).toBeNull();
    expect(within(badge as HTMLElement).queryByText("0")).toBeNull();
    expect(within(badge as HTMLElement).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("draws the box id under the box, 'host' for a console principal", async () => {
    await open("/settings/security/critic", ["session", "critic", "sentinel"], 0,
         { critic: { runs_in: "the console's model lane" } });
    screen.getByRole("heading", { name: "Agent critic" });
    expect(screen.getByText("host")).toBeTruthy();
  });

  it("words the critic's last activity as the page does and counts its verdicts only once it has judged", async () => {
    const last = { ts: Date.now(), status: "concur", what: "write_file", reason: null };
    await open("/settings/security/critic", ["session", "critic", "sentinel"], 0, { critic: {
      kind: "reviewer", tier: "T5", scope: "task · tool · rule · digest", last_run: last,
      verdicts: { concur: 2, challenge: 1 } } });
    screen.getByRole("heading", { name: "Agent critic" });
    const card = document.querySelector("[data-spec='agents.critic']") as HTMLElement;
    expect(within(card).getByText("task · tool · rule · digest")).toBeTruthy();
    screen.getByText("concur on write_file");
    expect(screen.getByText("2 concur · 1 challenge, today")).toBeTruthy();
    expectNoLevers();
  });

  it("control: a critic that judged nothing draws no counts and no activity", async () => {
    await open("/settings/security/critic", ["session", "critic", "sentinel"], 0, { critic: {
      kind: "reviewer", tier: "T5", verdicts: { concur: 0, challenge: 0 } } });
    screen.getByRole("heading", { name: "Agent critic" });
    expect(screen.queryByText(/today$/)).toBeNull();
    expect(screen.queryByText(/ on /)).toBeNull();
  });

  it("says local on the detail of a model that cost nothing on this machine", async () => {
    await open("/settings/security/critic", ["session", "critic", "sentinel"], 0,
         { critic: { tokens_today: 90, cost_today: 0, price_today: "local" } });
    screen.getByRole("heading", { name: "Agent critic" });
    expect(screen.getByText("local")).toBeTruthy();
  });

  it("names the safety check's first card for its own region", async () => {
    await open("/settings/security/sentinel", ["session", "sentinel"]);
    screen.getByRole("heading", { name: "Agent sentinel" });
    expect(document.querySelector("[data-spec='agents.sentinel']")).not.toBeNull();
  });

  it("says so for an agent the response does not name", async () => {
    await open("/settings/security/analyst", ["session", "sentinel"]);
    expect(screen.getByText("No such agent.")).toBeTruthy();
  });
});

describe("what an agent spent today", () => {
  it("says local only for calls that stayed here, not priced for an endpoint declared free, and a dash for no calls or an unsourced figure", async () => {
    const { costText } = await import("../src/surfaces/settings/roster/words");
    const p = { ...base, name: "x", title: "X", role: "", tier: "T3", tokens_today: 10, cost_today: 0, price_today: "local" };
    expect(costText(p as never)).toBe("local");
    expect(costText({ ...p, price_today: "unpriced" } as never)).toBe("not priced");   // the same $0 and tokens, on an endpoint declared free
    expect(costText({ ...p, tokens_today: 0, price_today: "none" } as never)).toBe("—");
    expect(costText({ ...p, cost_today: null, price_today: null } as never)).toBe("—");
    expect(costText({ ...p, cost_today: 0.004, price_today: "priced" } as never)).toBe("<$0.01");
    expect(costText({ ...p, cost_today: 0.42, price_today: "priced" } as never)).toBe("$0.42");
  });
});
