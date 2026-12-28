/* Plugins is the door Extensions was. Every old address lands on the place that answers its
 * question, and the shell lights exactly one door for it. Driven through the real shell: a table
 * that names the right rows proves nothing about which of them the router picks. */
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { App } from "../src/kernel/shell/App";
import { FILESYSTEM } from "./plugin-detail-world";

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

async function visit(path: string) {
  render(<MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>);
  return await screen.findByRole("heading", { level: 1 });
}

/** An install page draws its own way back, to the Marketplace for an add: it is ready when that is drawn. */
async function visitInstall(path: string) {
  render(<MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>);
  return await screen.findByRole("link", { name: "back to Marketplace" });
}

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) =>
    Promise.resolve(path === "/plugins" || path.startsWith("/approvals") ? [] : path === "/plugins/filesystem" ? FILESYSTEM : path === "/settings" ? { settings: [] } : {}));
});

describe("the old Extensions addresses", () => {
  for (const old of ["/extensions", "/extensions/mcp", "/extensions/skills", "/extensions/surfaces",
                     "/extensions/add", "/connectors", "/skills"]) {
    it(`${old} lands on Plugins`, async () => {
      expect((await visit(old)).textContent).toBe("Plugins");
      expect(screen.getByTestId("where").textContent).toBe("/plugins");
    });
  }

  it("/marketplace lands on the Marketplace tab of Plugins", async () => {
    expect((await visit("/marketplace")).textContent).toBe("Plugins");
    expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace");
  });

  it("a connector's own page lands in Settings › Security, where its sync lives", async () => {
    expect((await visit("/extensions/connector/gmail")).textContent).toBe("Security");
    expect(screen.getByTestId("where").textContent).toBe("/settings/security");
  });

  it("/approvals is a page of Today: it lights Today, in the rail and the tab bar, with a way back to Today", async () => {
    expect((await visit("/approvals")).textContent).toBe("Approvals");
    expect(screen.getByTestId("where").textContent).toBe("/approvals");
    const lit = screen.getAllByRole("link", { current: "page" });
    expect(new Set(lit.map((link) => link.textContent))).toEqual(new Set(["Today"]));
    expect(screen.getByRole("link", { name: "back to Today" }).getAttribute("href")).toBe("/today");
  });

  it("the deleted Policy panel lands on Settings", async () => {
    await visit("/settings/policy");
    expect(screen.getByTestId("where").textContent).toBe("/settings");
  });

  it("the deleted Usage panel lands on Activity's Usage", async () => {
    await visit("/settings/usage");
    expect(screen.getByTestId("where").textContent).toBe("/activity/usage");
  });
});

describe("the Plugins door", () => {
  for (const path of ["/plugins", "/plugins/install/j1", "/plugins/filesystem"]) {
    it(`lights the one rail slot that is Plugins at ${path}`, async () => {
      await (path.includes("/install/") ? visitInstall(path) : visit(path));
      /* The rail's slot: the door's own tab bar (Installed, Marketplace) lights its tab beside it, and is not a second slot. */
      const lit = screen.getAllByRole("link", { current: "page" }).filter((link) => !link.closest("nav[aria-label='Plugins views'], nav[aria-label='tabs']"));
      expect(lit.map((link) => link.textContent)).toEqual(["Plugins"]);
    });
  }

  it("draws one way back under the door and none on the door: an install goes back to the Marketplace, the old Add is the Marketplace, which has none", async () => {
    await visitInstall("/plugins/install/j1");
    expect(screen.getAllByRole("link", { name: "back to Marketplace" }).length).toBe(1);
    expect(screen.queryByRole("link", { name: "back to Plugins" })).toBeNull();
    cleanup();
    await visit("/plugins/add");
    expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace");
    expect(screen.queryByRole("link", { name: /^back to/ })).toBeNull();
    cleanup();
    await visit("/plugins/marketplace");
    expect(screen.queryByRole("link", { name: /^back to/ })).toBeNull();
  });

  it("draws a plugin's own page at its name, with one back link to Plugins and the plugin as the heading", async () => {
    expect((await visit("/plugins/filesystem")).textContent).toBe("Filesystem");
    expect(screen.getAllByRole("link", { name: "back to Plugins" }).length).toBe(1);
    expect(screen.queryByText(/not built yet/)).toBeNull();
  });

  it("does not take the install address for a plugin's name", async () => {
    await visitInstall("/plugins/install/j1");
    expect(screen.queryByRole("heading", { level: 1, name: "Filesystem" })).toBeNull();
    expect(mocks.api).toHaveBeenCalledWith("/plugins/install/j1");
    expect(mocks.api).not.toHaveBeenCalledWith("/plugins/install", expect.anything());
  });

  for (const word of ["checked", "install"]) {
    it(`never draws a plugin's page at /plugins/${word}: it lands on the list, and nothing reads it as a plugin`, async () => {
      mocks.api.mockImplementation((path: string) => Promise.resolve(
        path === "/plugins" ? [] : path === "/plugins/checked" ? [{ name: "filesystem", title: "Filesystem", tier: "low", version: "1.0.2", installed: false }] : {}));
      expect((await visit(`/plugins/${word}`)).textContent).toBe("Plugins");
      expect(screen.getByTestId("where").textContent).toBe("/plugins");
      expect(mocks.api).not.toHaveBeenCalledWith(`/plugins/${word}`);
      expect(screen.queryByText(/No plugin by that name/)).toBeNull();
    });
  }

  it("leaves no link in the rail to the address that was retired", async () => {
    await visit("/plugins");
    const hrefs = screen.getAllByRole("link").map((link) => link.getAttribute("href") ?? "");
    expect(hrefs.filter((href) => href.startsWith("/extensions"))).toEqual([]);
    expect(screen.queryByRole("link", { name: "Add an extension" })).toBeNull();
  });
});
