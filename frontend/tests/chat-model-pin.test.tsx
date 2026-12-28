/* The model pick belongs to the conversation: choosing a model PATCHes `/sessions/{id} {model}`,
 * choosing Auto undoes it, and the pick shown is the one the server holds. A write the server
 * refused is said and the pick goes back, because a pick the server did not take would be a turn
 * answered by a model the owner did not choose. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));

import Chat from "../src/surfaces/chat/Chat";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import refusal from "./fixtures/wire/refusal.json";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

const LISTED = { data: [
  { id: "openassist-auto", kind: "class", label: "Auto", provider: "the chat chain", tags: [] },
  { id: "custom/stub-large", kind: "provider", provider: "custom", label: "stub-large", tags: [], available: true },
  { id: "custom/stub-small", kind: "provider", provider: "custom", label: "stub-small", tags: [], available: true },
] };

let held: string | null = null;
let refuse: string | null = null;
let stored: unknown[] = [];

beforeEach(() => {
  held = null;
  refuse = null;
  stored = [];
  catalogDown = null;
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: { model?: string } }) => {
    if (path === "/models") return catalogDown ? Promise.reject(new Error(catalogDown)) : Promise.resolve(LISTED);
    if (path === "/models/chain") {
      return Promise.resolve({ answers_now: "custom/stub-large", chain: [
        { model: "custom/stub-large", available: true, answers_now: true, last_ok_ms: 1_760_000_000_000 }] });
    }
    if (path === "/sessions" && init?.method === "POST") return Promise.resolve({ id: "s9" });
    if (path === "/sessions/s1" && init?.method === "PATCH") {
      if (refuse) return Promise.reject(new Error(refuse));
      held = init.body?.model === "openassist-auto" ? null : init.body?.model ?? null;
      return Promise.resolve({ model: held });
    }
    if (path === "/sessions/s9" && init?.method === "PATCH") return Promise.resolve({ model: init.body?.model });
    if (path.startsWith("/sessions/")) {
      return Promise.resolve({ id: path.split("/")[2], messages: stored, title: "x", tree: [], head_id: null, model: held });
    }
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    return Promise.resolve({});
  });
  mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
    onFrame("accepted", { trace_id: "t1", message_id: 1 });
    onFrame("done", { status: "ok", output: "done", cost: 0 });
    return Promise.resolve();
  });
});

function open(path = "/chat/s1") {
  render(
    <TurnProvider>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
      </MemoryRouter>
    </TurnProvider>);
}

/* The pill names the model (short) and opens the model menu; a model is picked by tapping its row there. The pill toggles, so it is only pressed when the menu is shut. */
const pickEl = async () => (await screen.findByRole("combobox", { name: "model" })) as HTMLButtonElement;
const rows = async (pill: HTMLElement) => {
  if (!screen.queryByRole("dialog", { name: "Choose a model" })) fireEvent.click(pill);
  const dialog = await screen.findByRole("dialog", { name: "Choose a model" });
  return within(dialog).getAllByRole("option") as HTMLButtonElement[];
};
const choose = async (pill: HTMLElement, id: string) => {
  const row = (await rows(pill)).find((o) => (o.getAttribute("aria-label") ?? "Auto") === id || (id === "openassist-auto" && o.textContent?.startsWith("Auto")));
  fireEvent.click(row!);
};
const patches = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "PATCH");

let catalogDown: string | null = null;

describe("the chat pick", () => {
  it("lists every listed model by provider once the catalog is read", async () => {
    open();
    const pick = await pickEl();
    await waitFor(async () => expect((await rows(pick)).map((o) => o.getAttribute("aria-label") ?? "Auto"))
      .toEqual(["Auto", "custom/stub-large", "custom/stub-small"]));
  });

  it("says when the models could not be read, and reads them again on Retry", async () => {
    catalogDown = "the console is down";
    open();
    expect(await screen.findByText("Could not read the models: the console is down")).toBeTruthy();
    catalogDown = null;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    const pick = await pickEl();
    await waitFor(async () => expect((await rows(pick)).length).toBe(3));
    expect(screen.queryByText(/Could not read the models/)).toBeNull();
  });

  it("pins the conversation to the model picked, and Auto undoes it", async () => {
    open();
    const pick = await pickEl();
    await waitFor(async () => expect((await rows(pick)).length).toBe(3));
    await choose(pick, "custom/stub-small");
    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0]).toEqual(["/sessions/s1", { method: "PATCH", body: { model: "custom/stub-small" } }]);
    await waitFor(() => expect(pick.textContent).toBe("stub-small"));

    await choose(pick, "openassist-auto");
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(patches()[1]?.[1].body).toEqual({ model: "openassist-auto" });
    await waitFor(() => expect(pick.textContent).toBe("Auto · stub-large"));
  });

  it("opens a conversation on the model the server holds for it", async () => {
    held = "custom/stub-small";
    open();
    const pick = await pickEl();
    await waitFor(() => expect(pick.textContent).toBe("stub-small"));
  });

  it("goes back to what it was and says why when the server refuses the pick", async () => {
    refuse = "model must be Auto or a model an enrolled provider has listed";
    open();
    const pick = await pickEl();
    await waitFor(async () => expect((await rows(pick)).length).toBe(3));
    await choose(pick, "custom/stub-small");
    expect(await screen.findByText(/not saved.*enrolled provider has listed/)).toBeTruthy();
    await waitFor(() => expect(pick.textContent).toBe("Auto · stub-large"));
  });

  it("pins a new conversation to the pick in the call that makes it, so a refused pick leaves no conversation behind", async () => {
    open("/chat");
    const pick = await pickEl();
    await waitFor(async () => expect((await rows(pick)).length).toBe(3));
    await choose(pick, "custom/stub-small");
    expect(patches()).toHaveLength(0);
    const box = await screen.findByRole("textbox", { name: "message" });
    fireEvent.change(box, { target: { value: "hello" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
    expect(patches()).toEqual([]);
    const made = mocks.api.mock.calls.filter(([p, init]) => p === "/sessions" && init?.method === "POST");
    expect(made).toHaveLength(1);
    expect((made[0]![1] as { body: unknown }).body).toMatchObject({ model: "custom/stub-small" });
  });
});

describe("a refusal's way out to the picker", () => {
  /* THE STORED REFUSED ROW THE DOOR REALLY SENDS, in a real conversation page: the card's "Pick another model" opens the page's own sheet (it has no pill to hang a popover from),
     and a tap on a model pins the conversation to it, as the pill does. */
  it("opens the picker from the failed turn and pins the conversation to the model tapped", async () => {
    stored = [{ id: 1, seq: 1, role: "user", content: "Draft a reply to Alex", created_ms: 1 },
      { id: 2, seq: 2, role: "assistant", trace_id: "t2", created_ms: 2, work: [], ...refusal.message }];
    open();

    fireEvent.click(await screen.findByRole("button", { name: "Pick another model" }));
    const dialog = await screen.findByRole("dialog", { name: "Model" });
    fireEvent.click(within(dialog).getByRole("option", { name: "custom/stub-small" }));

    await waitFor(() => expect(patches()).toHaveLength(1));
    expect(patches()[0]).toEqual(["/sessions/s1", { method: "PATCH", body: { model: "custom/stub-small" } }]);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Model" })).toBeNull());
    expect(screen.getByRole("link", { name: /Open GitHub.s tools/ }).getAttribute("href")).toBe("/plugins/github");
  });
});
