/* The roster of agents is Advanced's Agents page (`/advanced/agents`, where /agents lands) and a section of How it works, not a door and not the foot of Settings › Security; an agent's
 * own page keeps its name under `/advanced/agents/<name>`, and ⌘K offers Agents as the one row that leads there.
 * Driven through the real shell: a table that names the right rows proves nothing about which of
 * them the router picks. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { App } from "../src/kernel/shell/App";
import { CommandProvider, useCommands } from "../src/kernel/shell/commands";
import { ShellCommands } from "../src/kernel/shell/ShellCommands";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { quiet } from "./fixtures/settingsWorld";

const principal = (name: string, tier: string) => ({
  name, title: `Agent ${name}`, role: `${name} does its work.`, never: "do the thing", kind: "box",
  tier, runs_in: "somewhere", box: null, job: null, scope: null, lane: null, thinks: true, taint: null,
  state: "idle", last_run: null, tokens_today: null, cost_today: null, route: "chat once",
  reaches: { network: null, files: null, door: null },
});
const ROSTER = {
  count: 2, tiers: { T1: "trusted code", T3: "your turn" },
  door: { routes: ["POST /chat"], decisions_today: 4, chain: null },
  principals: [principal("session", "T3"), principal("sentinel", "T1")],
};
const ASK = { key: "ask.read", label: "read", help: "", kind: "enum", choices: ["allow", "ask", "deny"],
              minimum: null, maximum: null, value: "allow" };

/** The lazy chunks (Settings, then the roster's) load behind a Suspense; a loaded machine can take longer than a second. */
const SLOW = { timeout: 8000 };

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

async function visit(path: string, title = "Settings") {
  render(<MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>);
  return await screen.findByRole("heading", { level: 1, name: title }, SLOW);
}

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(
    path === "/agents" ? ROSTER
      : path === "/settings" ? { settings: [ASK] }
      : path === "/runs" ? { items: [], states: { waiting: 0 } }
      : path === "/schedule" ? { history: [] }
      : path === "/connect/status" ? { items: [], hostd_reachable: true }
      : path === "/vault" ? { entries: [] }
      : path.startsWith("/vault/audit") ? { name: null, rows: [], chain: {
        state: "verified", rows: 0, break_at: null, anchor: "anchored", findings: [], checked_ms: 1_800_000_000_000 } }
      : path === "/approvals/grants" ? quiet(path)
      : path.startsWith("/approvals") ? [] : quiet(path)));
});

describe("Agents is a page of Advanced and a section of How it works, not the foot of Settings › Security", () => {
  it("/agents lands on Advanced's Agents page: its own heading, the roster, and Advanced lit", async () => {
    await visit("/agents", "Agents");
    expect(screen.getByTestId("where").textContent).toBe("/advanced/agents");
    expect(await screen.findByRole("heading", { name: "Two agents work for you." }, SLOW)).toBeTruthy();
    screen.getByRole("link", { name: "Agent session" });
    expect(screen.queryByText("Password")).toBeNull();
    const lit = screen.getAllByRole("link", { current: "page" });
    expect(new Set(lit.map((link) => link.textContent))).toEqual(new Set(["Advanced"]));
  });

  it("How it works still holds the roster as a section", async () => {
    await visit("/security", "How it works");
    expect(await screen.findByRole("heading", { level: 2, name: "Who works for you" }, SLOW)).toBeTruthy();
  });

  it("an agent's own page keeps its name under Agents and stands alone there", async () => {
    await visit("/agents/session", "Agents");
    expect(screen.getByTestId("where").textContent).toBe("/advanced/agents/session");
    expect(await screen.findByRole("heading", { name: "Agent session" }, SLOW)).toBeTruthy();
    expect(screen.getByRole("link", { name: "All agents" }).getAttribute("href")).toBe("/advanced/agents");
  });

  it("an old address of an agent's page, under Settings › Security, lands on it", async () => {
    await visit("/settings/security/session", "Agents");
    expect(screen.getByTestId("where").textContent).toBe("/advanced/agents/session");
  });

  it("a roster that cannot be read says so, with its Retry", async () => {
    const good = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) =>
      path === "/agents" ? Promise.reject(new Error("the roster is down")) : good(path));
    await visit("/security", "How it works");
    const section = await screen.findByLabelText("Agents", {}, SLOW);
    const failed = await within(section).findByTestId("failed-to-load", {}, SLOW);
    expect(failed.textContent).toContain("Could not read the agents roster: the roster is down");
    within(failed).getByRole("button", { name: /retry/i });
    expect(section.querySelector("[data-spec='agents.door']")).toBeNull();
  });

  it("Security holds the account and the connected accounts and no roster", async () => {
    await visit("/settings/security", "Security");
    expect(await screen.findByText("Password", {}, SLOW)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Agent session" })).toBeNull();
    expect(mocks.api.mock.calls.some(([p]) => p === "/agents")).toBe(false);
  });

  it("the roster is not the long page's: Settings itself does not draw it", async () => {
    await visit("/settings/appearance");
    await screen.findByRole("heading", { name: "Appearance" }, SLOW);
    expect(screen.queryByRole("link", { name: "Agent session" })).toBeNull();
    expect(mocks.api.mock.calls.some(([p]) => p === "/agents")).toBe(false);
  });

  it("the rail draws no Agents door", async () => {
    await visit("/settings");
    expect(screen.queryByRole("link", { name: "Agents" })).toBeNull();
  });
});

describe("⌘K", () => {
  function Offered() {
    return <ul>{useCommands().map((c) => <li key={c.id}>{c.id}|{c.title}</li>)}</ul>;
  }

  it("offers no Agents door, only the one Agents row that leads to How it works, and still offers Settings", () => {
    render(<MemoryRouter><TurnProvider><CommandProvider><ShellCommands /><Offered /></CommandProvider></TurnProvider></MemoryRouter>);
    const rows = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(rows).toContain("go:settings|Settings");
    // ⌘K lists one Agents row, and it opens the roster, which is a section of How it works; the page has no door of its own.
    expect(rows.filter((row) => /agents/i.test(row))).toEqual(["go:agents|Agents"]);
  });
});
