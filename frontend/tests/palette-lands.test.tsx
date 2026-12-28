/* ⌘K's rows all go somewhere real (CH18): every row that navigates lands on a path the registry owns (never the not-found page), the setup replay is offered by its own
 * name ("Run setup again", not "Welcome"), and a space the owner has is a row that opens it. */
import { act, render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), say: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
vi.mock("../src/kernel/lib/said", async (real) => ({ ...(await real<Record<string, unknown>>()), say: mocks.say }));

import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { CommandProvider, useCommands, type Command } from "../src/kernel/shell/commands";
import { viewOf } from "../src/kernel/shell/nav";
import { ShellCommands } from "../src/kernel/shell/ShellCommands";
import { VIEWS } from "../src/surfaces";

beforeEach(() => { mocks.api.mockReset(); mocks.say.mockReset(); mocks.api.mockResolvedValue({}); });

const SPACES = [{ name: "homelab", title: "Homelab", icon: "homelab", hue: null }] as never;
let offered: Command[] = [];
let where = "";

function Probe() {
  offered = useCommands();
  where = useLocation().pathname;
  return null;
}
function open() {
  render(<MemoryRouter initialEntries={["/today"]}><TurnProvider><CommandProvider><ShellCommands spaces={SPACES} /><Probe /></CommandProvider></TurnProvider></MemoryRouter>);
}

describe("the palette's rows", () => {
  it("each land on a page the registry owns", async () => {
    open();
    const unreal: string[] = [];
    let moved = 0;
    for (const command of offered) {
      const from = where;
      await act(async () => { void command.run(); });
      if (where === from) continue;
      moved += 1;
      if (!viewOf(where, VIEWS)) unreal.push(`${command.title} -> ${where}`);
    }
    expect(moved).toBeGreaterThan(20);
    expect(unreal).toEqual([]);
  });

  it("offers the setup replay as Run setup again, and the space the owner has", () => {
    open();
    const titles = offered.map((c) => c.title);
    expect(titles).toContain("Run setup again");
    expect(titles).not.toContain("Welcome");
    expect(titles).toContain("Homelab");
  });

  it("Run setup again puts the setup back to new first, as Settings does, then opens the steps", async () => {
    open();
    await act(async () => { void offered.find((c) => c.title === "Run setup again")!.run(); });
    expect(mocks.api).toHaveBeenCalledWith("/settings", { method: "PUT", body: { values: { "setup.state": "new" } } });
    expect(where).toBe("/welcome");
  });

  it("opens nothing, and says so, when the setup could not be put back", async () => {
    mocks.api.mockRejectedValue(new Error("the settings are not writable"));
    open();
    await act(async () => { void offered.find((c) => c.title === "Run setup again")!.run(); });
    expect(where).toBe("/today");
    expect(mocks.say).toHaveBeenCalledWith(expect.stringContaining("Setup was not restarted: the settings are not writable"));
  });
});
