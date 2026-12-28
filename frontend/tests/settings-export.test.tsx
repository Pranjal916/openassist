/* Settings › Data & export: "Export everything" has five states and no more: idle, building, ready
 * to download, failed with a reason, and refused over the policy's size bound with the figure.
 * The copy is the `settings.export` region's. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), download: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  download: mocks.download,
}));

import { ApiError } from "../src/kernel/lib/api";
import { quiet } from "./fixtures/settingsWorld";
import { localName } from "../src/surfaces/settings/Export";
import Settings from "../src/surfaces/settings/Settings";

/* The server stamps the name in UTC; the page shows it in this machine's time. These tests run in UTC so the name they read is the one the server sent. */
const archive = (bytes = 3 * 1024 * 1024, filename = "openassist-export-20261020-101500.zip") => ({
  blob: new Blob([new Uint8Array(bytes)]), filename,
});
const panel = () => render(<MemoryRouter initialEntries={["/settings/data"]}><Settings /></MemoryRouter>);
const exportButton = () => screen.findByRole("button", { name: "Export" });

describe("Export everything", () => {
  const zone = process.env.TZ;
  beforeEach(() => {
    process.env.TZ = "UTC";
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(quiet(path)));
    mocks.download.mockReset();
    URL.createObjectURL = vi.fn(() => "blob:archive");
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => {
    cleanup();
    if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone;
  });

  it("idle: the copy and one Export button, and nothing says Planned", async () => {
    panel();
    expect(await screen.findByText("Export everything")).toBeTruthy();
    expect(screen.getByText("Memory folders, conversations, tasks and the audit chain, as one archive."))
      .toBeTruthy();
    expect(document.querySelector('[data-spec="settings.export"]')).toBeTruthy();
    expect(await exportButton()).toBeTruthy();
    expect(screen.queryByText(/planned/i)).toBeNull();
    expect(mocks.download).not.toHaveBeenCalled();
  });

  it("building, then ready: the button is busy while the server builds, then offers the file", async () => {
    let finish: (v: ReturnType<typeof archive>) => void = () => {};
    mocks.download.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    panel();
    fireEvent.click(await exportButton());
    expect(mocks.download).toHaveBeenCalledWith("/export");
    expect(screen.getByRole("button", { name: /Building/ }).getAttribute("aria-busy")).toBe("true");
    expect(screen.getByRole("status").textContent).toContain("Building the archive");

    finish(archive());
    const said = await screen.findByText(/Ready · 3\.0 MB · openassist-export-20261020-101500\.zip/);
    expect(said.textContent).toContain("No vault entries, tokens or sign-in cookies are in it.");

    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(click).toHaveBeenCalledTimes(1);
    const link = click.mock.contexts[0] as HTMLAnchorElement;
    expect(link.download).toBe("openassist-export-20261020-101500.zip");
    expect(link.href).toBe("blob:archive");
    click.mockRestore();
  });

  it("failed: says the reason and offers Try again, which builds again", async () => {
    mocks.download.mockRejectedValueOnce(new ApiError(503, "the database is locked"));
    panel();
    fireEvent.click(await exportButton());
    expect((await screen.findByRole("alert")).textContent).toBe("Export failed: the database is locked");
    mocks.download.mockResolvedValueOnce(archive(10));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText(/^Ready/);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("over the bound: refused with the server's figure, not as a generic failure", async () => {
    const figure = "The archive would be 300.0 MB (314572800 bytes), over the 256.0 MB bound "
      + "(268435456 bytes, agent.export_bytes_max in config/policy.json). Nothing was built.";
    mocks.download.mockRejectedValue(new ApiError(413, figure, "export_too_large"));
    panel();
    fireEvent.click(await exportButton());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(`Too big to export. ${figure}`);
    expect(alert.textContent).not.toContain("Export failed");
    await waitFor(() => expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy());
  });

  it("lets go of the archive it was holding when the panel closes", async () => {
    mocks.download.mockResolvedValue(archive(10));
    const { unmount } = panel();
    fireEvent.click(await exportButton());
    await screen.findByText(/^Ready/);
    unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:archive");
  });
});

/* The file was dated tomorrow (the server's clock is UTC) and an archive of a few hundred KB said "0.0 MB". */
describe("the export file's name and size", () => {
  const zone = process.env.TZ;
  afterEach(() => { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; });

  it("dates the file in local time: a late evening in the Americas is still that day, not the next one in UTC", () => {
    process.env.TZ = "America/Los_Angeles";
    expect(localName("openassist-export-20261117-023000.zip")).toBe("openassist-export-20261116-183000.zip");
    process.env.TZ = "Asia/Tokyo";
    expect(localName("openassist-export-20261116-203000.zip")).toBe("openassist-export-20261117-053000.zip");
    process.env.TZ = "UTC";
    expect(localName("openassist-export-20261116-203000.zip")).toBe("openassist-export-20261116-203000.zip");
  });

  it("keeps a name that is not the server's stamp as it came", () => {
    expect(localName("openassist-export.zip")).toBe("openassist-export.zip");
  });

  it("offers the local name to download and says it on the ready line", async () => {
    process.env.TZ = "America/Los_Angeles";
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(quiet(path)));
    URL.createObjectURL = vi.fn(() => "blob:archive");
    URL.revokeObjectURL = vi.fn();
    mocks.download.mockResolvedValue(archive(10, "openassist-export-20261117-023000.zip"));
    panel();
    fireEvent.click(await exportButton());
    expect((await screen.findByText(/^Ready/)).textContent).toContain("openassist-export-20261116-183000.zip");
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe("openassist-export-20261116-183000.zip");
    click.mockRestore();
  });

  it("says a small archive in KB, not 0.0 MB, and a big one in MB", async () => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(quiet(path)));
    URL.createObjectURL = vi.fn(() => "blob:archive");
    URL.revokeObjectURL = vi.fn();
    mocks.download.mockResolvedValueOnce(archive(250 * 1024));
    const first = panel();
    fireEvent.click(await exportButton());
    const said = (await screen.findByText(/^Ready/)).textContent ?? "";
    expect(said).toContain("250 KB");
    expect(said).not.toContain("0.0 MB");
    first.unmount();
    mocks.download.mockResolvedValueOnce(archive(3 * 1024 * 1024));
    panel();
    fireEvent.click(await exportButton());
    expect((await screen.findByText(/^Ready/)).textContent).toContain("3.0 MB");
  });
});
