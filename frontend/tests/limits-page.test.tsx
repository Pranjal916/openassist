/* `/limits`: the platform's limits in the words `GET /policy` serves, never as config keys, with a hard line locked. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Limits from "../src/surfaces/limits/Limits";

const bound = (over: Record<string, unknown>) => ({
  value: 600, kind: "number", range: [60, 3600], source: "the file", floor: false, unit: "seconds", note: "", group: "Agent", file: "config/policy.json", running: null,
  range_display: { low: "1 min", high: "1 hour" }, ...over,
});

describe("the Limits page", () => {
  it("prints each limit by its label and display, with its range, and locks a floor", async () => {
    mocks.api.mockResolvedValue({ bounds: [
      bound({ key: "max_bash_seconds", label: "Longest command it may run", display: "10 min" }),
      bound({ key: "pause_irreversible", label: "Stop and ask before anything that can't be undone", display: "On", value: true, kind: "bool",
              range: null, range_display: null, floor: true, unit: "switch", note: "Fixed: it always stops and asks.", group: "Network and safety" }),
    ] });
    render(<MemoryRouter><Limits /></MemoryRouter>);
    const agent = within(await screen.findByRole("list", { name: "Agent" })).getAllByRole("listitem");
    const safety = within(screen.getByRole("list", { name: "Network and safety" })).getAllByRole("listitem");
    const list = [...agent, ...safety];
    expect(list).toHaveLength(2);
    expect(within(list[0]!).getByText("Longest command it may run")).toBeTruthy();
    expect(within(list[0]!).getByText("10 min")).toBeTruthy();
    expect(within(list[0]!).getByText("From 1 min to 1 hour")).toBeTruthy();
    expect(within(list[1]!).getByText(/Locked/)).toBeTruthy();
    expect(within(list[1]!).queryByText(/^From /)).toBeNull();
    expect(screen.queryByText("max_bash_seconds")).toBeNull();
    expect(within(list[0]!).getByText("Set in config/policy.json")).toBeTruthy();
  });

  it("groups the rows under headings, names each source, and says how to change a limit", async () => {
    mocks.api.mockResolvedValue({ bounds: [
      bound({ key: "max_bash_seconds", label: "Longest command it may run", display: "1 hour", running: { display: "10 min", service: "agent" } }),
      bound({ key: "routing:interactive_caps.max_tool_calls", label: "Tool calls in one chat answer", display: "80", unit: "count",
              range: null, range_display: null, file: "config/routing.json" }),
      bound({ key: "agent.skill_days", label: "Days it looks back for repeated tasks", display: "14 days", unit: "days",
              range: null, range_display: null, group: "Skills and tasks", source: "you" }),
      bound({ key: "env:OPENASSIST_JOBS_SHARE_OF_DAY", label: "Share of the daily spending ceiling scheduled work may use", display: "50%", unit: "share",
              range: null, range_display: null, group: "Skills and tasks", source: "environment", file: "", running: { display: "50%", service: "vault" } }),
    ] });
    render(<MemoryRouter><Limits /></MemoryRouter>);
    const agent = within(await screen.findByRole("list", { name: "Agent" })).getAllByRole("listitem");
    expect(agent).toHaveLength(2);
    expect(within(agent[0]!).getByText(
      "Ceiling 1 hour, in config/policy.json; the running value is set in the agent's environment (default 10 min).")).toBeTruthy();
    expect(within(agent[0]!).getByText("10 min")).toBeTruthy();
    expect(within(agent[0]!).getByText("default")).toBeTruthy();
    expect(within(agent[0]!).queryByText("1 hour")).toBeNull();
    expect(within(agent[1]!).getByText("Set in config/routing.json")).toBeTruthy();
    const tasks = within(screen.getByRole("list", { name: "Skills and tasks" })).getAllByRole("listitem");
    expect(within(tasks[0]!).getByText("Set by you")).toBeTruthy();
    expect(within(tasks[1]!).getByText("Set in the vault's environment (default 50%).")).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Agent", "Skills and tasks"]);
    expect(screen.getByText(/To change a limit, edit/).textContent).toContain("the file its row names");
    expect(screen.getByText(/To change a limit, edit/).textContent).toContain("config/policy.json");
    expect(screen.getByText(/To change a limit, edit/).textContent).toContain("restart");
  });
});
