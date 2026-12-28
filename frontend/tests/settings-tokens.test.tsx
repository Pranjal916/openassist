/* Advanced's client tokens: listed by name with the last four characters, made after the owner names one (the value is in the one answer and gone when the sheet closes) and revoked after a confirm. A tap on New token mints nothing by itself, and a token's value is never read back from the list. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import { endpointOf } from "../src/surfaces/settings/Apps";
import Settings from "../src/surfaces/settings/Settings";
import { quiet } from "./fixtures/settingsWorld";

const DAY = Date.UTC(2026, 9, 28, 12);
const RAYCAST = { id: "a".repeat(16), name: "Raycast", scope: "chat", tail: "Q7xa", made_ms: DAY, last_used_ms: Date.now() - 2 * 3_600_000 };
const NAS = { id: "b".repeat(16), name: "Open WebUI on nas01", scope: "chat", tail: "k9Lm", made_ms: DAY, last_used_ms: null };
const VALUE = "oa_live_" + "x".repeat(43);

let tokens: unknown[];
let post: (body: unknown) => Promise<unknown>;
let del: (id: string) => Promise<unknown>;

beforeEach(() => {
  tokens = [RAYCAST, NAS];
  post = () => Promise.resolve({ ...RAYCAST, id: "c".repeat(16), name: "Laptop", tail: "xxxx", last_used_ms: null, token: VALUE });
  del = () => Promise.resolve({ revoked: true });
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
    if (path === "/tokens" && init?.method === "POST") return post(init.body);
    if (path.startsWith("/tokens/") && init?.method === "DELETE") return del(path.slice("/tokens/".length));
    if (path === "/tokens") return Promise.resolve(tokens);
    if (path === "/settings") return Promise.resolve({ settings: [] });
    return Promise.resolve(quiet(path));
  });
});

const open = () => render(<MemoryRouter initialEntries={["/settings/apps"]}><Settings /></MemoryRouter>);
const posts = () => mocks.api.mock.calls.filter(([p, init]) => p === "/tokens" && init?.method === "POST");

describe("the list", () => {
  it("names each token with its last four characters, scope, when it was made and when it was last used", async () => {
    open();
    const rows = await screen.findAllByTestId("client-token");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("Raycast"), expect.stringContaining("Open WebUI on nas01")]);
    expect(rows[0]!.textContent).toMatch(/oa_…Q7xa · chat · made Oct 28 · used 2h 0m ago/);
    expect(rows[1]!.textContent).toMatch(/oa_…k9Lm · chat · made Oct 28 · used never/);
    expect(screen.getByRole("button", { name: "Revoke Raycast" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "New token" })).toBeTruthy();
  });

  it("offers a way to make the first token when there are none, and does not claim a failed read means none", async () => {
    tokens = [];
    const first = open();
    expect(await screen.findByRole("button", { name: "New token" })).toBeTruthy();
    expect(screen.queryAllByTestId("client-token").length).toBe(0);
    first.unmount();
    mocks.api.mockImplementation((path: string) => path === "/tokens" ? Promise.reject(new ApiError(500, "the store failed", "boom")) : path === "/settings" ? Promise.resolve({ settings: [] }) : Promise.resolve(quiet(path)));
    open();
    expect(await screen.findByText(/Could not read the client tokens/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New token" })).toBeNull();
  });
});

describe("a server that has no tokens route", () => {
  it("says the tokens could not be read, not that something was not found", async () => {
    mocks.api.mockImplementation((path: string) => path === "/tokens" ? Promise.reject(new ApiError(404, "Not Found", "not_found")) : path === "/settings" ? Promise.resolve({ settings: [] }) : Promise.resolve(quiet(path)));
    open();
    expect(await screen.findByText(/Could not read the client tokens: this server does not offer them/)).toBeTruthy();
    expect(screen.queryByText("not found")).toBeNull();
  });
});

/** New token, a name typed, Create. */
async function makeOne(name = "Laptop") {
  fireEvent.click(await screen.findByRole("button", { name: "New token" }));
  const sheet = within(await screen.findByRole("dialog", { name: "New token" }));
  if (name) fireEvent.change(sheet.getByRole("textbox", { name: "Name" }), { target: { value: name } });
  return sheet;
}

describe("New token", () => {
  it("asks for a name first and mints nothing until Create: no token is made by the tap alone", async () => {
    open();
    const sheet = await makeOne("");
    expect(posts()).toHaveLength(0);
    expect((sheet.getByRole("button", { name: "Create token" }) as HTMLButtonElement).disabled).toBe(true);     // a blank name is not a name
    fireEvent.change(sheet.getByRole("textbox", { name: "Name" }), { target: { value: "   " } });
    expect((sheet.getByRole("button", { name: "Create token" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(sheet.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(posts()).toHaveLength(0);
  });

  it("makes the token with the name typed, trimmed, and shows the value once", async () => {
    open();
    const sheet = await makeOne("  Laptop  ");
    fireEvent.click(sheet.getByRole("button", { name: "Create token" }));
    const made = within(await screen.findByRole("dialog", { name: "Token created" }));
    expect(posts().map(([, init]) => init.body)).toEqual([{ name: "Laptop" }]);
    expect(made.getByTestId("new-token").textContent).toBe(VALUE);
    expect(made.getByText("Copy it now. It isn't shown again.")).toBeTruthy();
    fireEvent.click(made.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // The value is gone with the sheet: nothing on the page holds it.
    expect(document.body.textContent).not.toContain(VALUE);
  });

  it("refuses a name another token wears, in words, before anything is sent", async () => {
    open();
    const sheet = await makeOne("raycast");
    expect(sheet.getByText("You already have a token with that name.")).toBeTruthy();
    expect((sheet.getByRole("button", { name: "Create token" }) as HTMLButtonElement).disabled).toBe(true);
    expect(posts()).toHaveLength(0);
  });

  it("copies the value, and says when the browser would not", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    open();
    fireEvent.click((await makeOne()).getByRole("button", { name: "Create token" }));
    fireEvent.click(await screen.findByRole("button", { name: "Copy the token" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(VALUE));
    expect(await screen.findByText("Copied.")).toBeTruthy();
    Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn().mockRejectedValue(new Error("not allowed")) }, configurable: true });
    fireEvent.click(screen.getByRole("button", { name: "Copy the token" }));
    expect(await screen.findByText("Not copied: not allowed")).toBeTruthy();
  });

  it("says why a token was refused and closes the sheet", async () => {
    post = () => Promise.reject(new ApiError(409, "25 tokens are live; revoke one you no longer use first", "too_many_tokens"));
    open();
    fireEvent.click((await makeOne()).getByRole("button", { name: "Create token" }));
    expect(await screen.findByText(/25 tokens are live/)).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect((screen.getByRole("button", { name: "New token" }) as HTMLButtonElement).disabled).toBe(false);      // and the owner can try again
  });

  it("says so when the server finds the name taken (a second tab made it) and reads the list again", async () => {
    post = () => Promise.reject(new ApiError(409, "You already have a token with that name.", "token_name_taken"));
    open();
    const sheet = await makeOne("Laptop");
    tokens = [...tokens, { id: "c".repeat(16), name: "Laptop", scope: "chat", tail: "xxxx", made_ms: DAY, last_used_ms: null }];
    fireEvent.click(sheet.getByRole("button", { name: "Create token" }));
    expect(await screen.findByText("Not made: You already have a token with that name.")).toBeTruthy();
    await waitFor(() => expect(screen.getAllByTestId("client-token").length).toBe(3));
  });

  it("lists the new token after it is made, by name and last four", async () => {
    open();
    tokens = [...tokens, { id: "c".repeat(16), name: "Laptop", scope: "chat", tail: "xxxx", made_ms: DAY, last_used_ms: null }];
    fireEvent.click((await makeOne()).getByRole("button", { name: "Create token" }));
    await screen.findByRole("dialog", { name: "Token created" });
    await waitFor(() => expect(screen.getAllByTestId("client-token").length).toBe(3));
    expect(screen.getAllByTestId("client-token")[2]!.textContent).toContain("oa_…xxxx");
  });
});

describe("Revoke", () => {
  it("asks first, naming the token and what revoking does, and ends nothing until the owner confirms", async () => {
    const deleted: string[] = [];
    del = (id) => { deleted.push(id); return Promise.resolve({ revoked: true }); };
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke Open WebUI on nas01" }));
    const ask = within(await screen.findByRole("dialog", { name: "Revoke Open WebUI on nas01?" }));
    expect(ask.getByText(/Anything using this token stops working at once/)).toBeTruthy();
    expect(deleted).toEqual([]);
    fireEvent.click(ask.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(deleted).toEqual([]);
    expect(screen.getAllByTestId("client-token").length).toBe(2);
  });

  it("ends the token it names once confirmed, says so, and the list reads again", async () => {
    const deleted: string[] = [];
    del = (id) => { deleted.push(id); tokens = tokens.filter((t) => (t as { id: string }).id !== id); return Promise.resolve({ revoked: true }); };
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke Open WebUI on nas01" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Revoke" }));
    expect((await screen.findByTestId("toast")).textContent).toContain("Token revoked.");
    expect(deleted).toEqual(["b".repeat(16)]);
    await waitFor(() => expect(screen.getAllByTestId("client-token").length).toBe(1));
    expect(screen.queryByText("Open WebUI on nas01")).toBeNull();
  });

  it("says when it could not be revoked and keeps the token listed", async () => {
    del = () => Promise.reject(new ApiError(404, "No live token has that id.", "no_such_token"));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke Raycast" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Revoke" }));
    expect(await screen.findByText(/Not revoked: .*No live token has that id/)).toBeTruthy();
    expect(screen.queryByTestId("toast")).toBeNull();
    expect(screen.getAllByTestId("client-token").length).toBe(2);
  });
});

describe("the address a client is pointed at", () => {
  it("is the door's /v1, where the three routes a token opens are", () => {
    // The door's own prefix is pinned on the Python side (`tests/api/test_client_tokens.py`), which reads this function: the frontend never reads core's source.
    expect(endpointOf("https://host")).toBe("https://host/v1");
  });
});
