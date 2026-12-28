/* NEW CHAT MAKES NO CONVERSATION. Pressing it opens `/chat/new`, a conversation not yet made: the head says "New chat", the box is there at every width, and nothing is stored until the
 * first message is sent, which makes the conversation and opens it. A New chat that is left unsent leaves nothing behind. Words typed before the press stay in the box and go to the new chat only. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ApiError } from "../src/kernel/lib/api";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));

import Chat from "../src/surfaces/chat/Chat";
import { SessionRail } from "../src/surfaces/chat/SessionRail";
import { activeSession } from "../src/surfaces/chat/SessionRow";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher { observe() {} disconnect() {} unobserve() {} }

/** A stored question and its answer, for the conversation the owner is in. */
const SAID = [
  { id: 1, seq: 1, role: "user", content: "first question" },
  { id: 2, seq: 2, role: "assistant", content: "first answer" },
];

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path === "/spaces") return Promise.resolve([{ name: "homelab", title: "Homelab" }]);
    if (path === "/sessions" && init?.method === "POST") return Promise.resolve({ id: "fresh" });
    if (path.startsWith("/sessions?")) return Promise.resolve([{ id: "old", title: "the old chat", messages: 2, updated_ms: Date.now() }]);
    if (path.startsWith("/sessions/")) {
      const id = path.split("/")[2]!;
      return Promise.resolve({ id, title: id, messages: id === "old" ? SAID : [], tree: [], head_id: null, cost: {}, updated_ms: Date.now() });
    }
    return Promise.resolve({});
  });
  mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
    onFrame("accepted", { trace_id: "t1", message_id: 1 });
    onFrame("done", { status: "ok", output: "done", cost: 0 });
    return Promise.resolve();
  });
});
afterEach(() => vi.unstubAllGlobals());

const Where = () => { const here = useLocation(); return <output data-testid="where">{here.pathname}{here.search}</output>; };
function draw(entry: string | { pathname: string; search?: string; state?: unknown }) {
  render(
    <TurnProvider>
      <MemoryRouter initialEntries={[entry]}>
        <Link to="/chat/other">go to the other chat</Link>
        <SessionRail />
        <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
        <Where />
      </MemoryRouter>
    </TurnProvider>);
}

const boxNow = () => screen.getByRole("textbox", { name: "message" }) as HTMLTextAreaElement;
const where = () => screen.getByTestId("where").textContent;
/** The conversations that received a turn: the stream's path names the one it was sent to. */
const sentTo = () => mocks.stream.mock.calls.map(([path]) => String(path));
const madeCount = () => mocks.api.mock.calls.filter(([path, init]) => path === "/sessions" && init?.method === "POST").length;
const read = (path: string) => mocks.api.mock.calls.some(([asked]) => asked === path);

describe("New chat", () => {
  it("opens a blank conversation and makes none: no POST, no read of a conversation called new, the box ready", async () => {
    draw("/chat/old");
    await screen.findByRole("heading", { level: 1, name: "old" });
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));

    expect(await screen.findByRole("heading", { level: 1, name: "New chat" })).toBeTruthy();
    expect(where()).toBe("/chat/new");
    expect(screen.getByText("Nothing said yet.")).toBeTruthy();
    expect(boxNow()).toBeTruthy();
    expect(screen.queryByText("first answer"), "nothing of the conversation the owner left").toBeNull();
    expect(madeCount()).toBe(0);
    expect(read("/sessions/new")).toBe(false);
    expect(screen.queryByRole("button", { name: "More for this conversation" }), "there is nothing to rename or pin yet").toBeNull();
  });

  it("is the conversation at every width: the page draws it, not the list that /chat is on a phone", async () => {
    draw("/chat/new");
    expect(await screen.findByRole("heading", { level: 1, name: "New chat" })).toBeTruthy();
    expect(screen.queryByRole("complementary", { name: "Chats" }), "the page is not the list").toBeNull();
    expect(boxNow()).toBeTruthy();
    expect(screen.getByRole("link", { name: "All chats" }).getAttribute("href"), "a phone's way back to the list").toBe("/chat");
  });

  it("stays where it is at a desk: it is where /chat goes, and nothing moves it on", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener() {}, removeEventListener() {} }));
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    await screen.findAllByRole("link", { name: /the old chat/ });
    await new Promise((r) => setTimeout(r, 30));
    expect(where()).toBe("/chat/new");
  });

  it("makes the conversation with the first message and opens it, once, sending to that one", async () => {
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    fireEvent.change(boxNow(), { target: { value: "second on the chain" } });
    fireEvent.keyDown(boxNow(), { key: "Enter" });

    await screen.findByRole("heading", { level: 1, name: "fresh" });
    expect(where()).toBe("/chat/fresh");
    await waitFor(() => expect(sentTo()).toHaveLength(1));
    expect(sentTo()[0]).toContain("/fresh");
    expect(madeCount()).toBe(1);
  });

  it("draws the first message at once, while the conversation is made and while its thread is first read", async () => {
    let made!: (row: { id: string }) => void;
    let readFresh!: (row: unknown) => void;
    const served = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/sessions" && init?.method === "POST") return new Promise((resolve) => { made = resolve; });
      if (path === "/sessions/fresh") return new Promise((resolve) => { readFresh = resolve; });
      return served(path, init);
    });
    mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
      onFrame("accepted", { trace_id: "t1", message_id: 1 });
      return new Promise(() => {});
    });
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    fireEvent.change(boxNow(), { target: { value: "hello there" } });
    fireEvent.keyDown(boxNow(), { key: "Enter" });
    expect(await screen.findByText("hello there")).toBeTruthy();
    expect(screen.queryByText("Nothing said yet."), "the message, not the empty chat").toBeNull();
    await act(async () => { made({ id: "fresh" }); });
    await waitFor(() => expect(where()).toBe("/chat/fresh"));
    expect(await screen.findByText("hello there")).toBeTruthy();
    expect(screen.queryByText(/loading the transcript/)).toBeNull();
    expect(document.querySelector(".skeleton"), "no skeleton for a chat this tab made").toBeNull();
    await act(async () => { readFresh({ id: "fresh", title: "fresh", messages: [], tree: [], head_id: null, cost: {}, updated_ms: Date.now() }); });
  });

  it("says an unknown chat is gone, with New chat, instead of drawing an empty one (m2)", async () => {
    const served = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => path === "/sessions/gone"
      ? Promise.reject(new ApiError(404, "not found", "no such session")) : served(path, init));
    draw("/chat/gone");
    const gone = await screen.findByText("This chat is gone.");
    fireEvent.click(within(gone.parentElement!.parentElement!).getByRole("link", { name: "New chat" }));
    await waitFor(() => expect(where()).toBe("/chat/new"));
  });

  it("puts the caret in the box at a desk, and leaves a phone's keyboard down (m1)", async () => {
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    expect(document.activeElement, "a phone: no focus taken").not.toBe(boxNow());
    cleanup();
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener() {}, removeEventListener() {} }));
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    await waitFor(() => expect(document.activeElement).toBe(boxNow()));
  });

  it("is not made again by a second press while it is blank", async () => {
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect(where()).toBe("/chat/new");
    expect(madeCount()).toBe(0);
  });

  it("keeps the words typed before the press in the box and sends them to the new chat, never to the one left", async () => {
    draw("/chat/old");
    await screen.findByRole("heading", { level: 1, name: "old" });
    fireEvent.change(boxNow(), { target: { value: "typed in the old one" } });
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    expect(boxNow().value).toBe("typed in the old one");

    fireEvent.keyDown(boxNow(), { key: "Enter" });
    await screen.findByRole("heading", { level: 1, name: "fresh" });
    await waitFor(() => expect(sentTo()).toHaveLength(1));
    expect(sentTo()[0]).toContain("/fresh");
    expect(sentTo().filter((path) => path.includes("/old"))).toEqual([]);
  });

  it("leaves nothing behind when it is not used: going to another chat makes no conversation either", async () => {
    draw("/chat/old");
    await screen.findByRole("heading", { level: 1, name: "old" });
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    fireEvent.click(screen.getByRole("link", { name: "go to the other chat" }));
    await screen.findByRole("heading", { level: 1, name: "other" });
    expect(madeCount()).toBe(0);
  });

  it("from a space stores nothing on the press, and the first message files it under that space in the one call that makes it", async () => {
    draw("/chat/new?space=homelab");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    expect(madeCount()).toBe(0);
    fireEvent.change(boxNow(), { target: { value: "did every backup finish?" } });
    fireEvent.keyDown(boxNow(), { key: "Enter" });

    await screen.findByRole("heading", { level: 1, name: "fresh" });
    expect(madeCount()).toBe(1);
    const made = mocks.api.mock.calls.find(([path, init]) => path === "/sessions" && init?.method === "POST")!;
    expect((made[1] as { body: unknown }).body).toMatchObject({ space: "homelab" });
    expect(mocks.api.mock.calls.filter(([, init]) => init?.method === "PATCH")).toEqual([]);
  });

  it("says which space a blank chat from a space files under, and the chip takes it off", async () => {
    draw("/chat/new?space=homelab");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    expect((await screen.findByText(/In Homelab/)).closest("[data-new-chat-space]")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not in Homelab" }));
    await waitFor(() => expect(where()).toBe("/chat/new"));
    expect(screen.queryByRole("button", { name: "Not in Homelab" })).toBeNull();
    fireEvent.change(boxNow(), { target: { value: "hello" } });
    fireEvent.keyDown(boxNow(), { key: "Enter" });
    await screen.findByRole("heading", { level: 1, name: "fresh" });
    const made = mocks.api.mock.calls.find(([path, init]) => path === "/sessions" && init?.method === "POST")!;
    expect((made[1] as { body: Record<string, unknown> }).body.space).toBeUndefined();
  });

  it("drops a space that is not installed from the address and is a plain new chat", async () => {
    draw("/chat/new?space=nowhere");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    await waitFor(() => expect(where()).toBe("/chat/new"));
    expect(screen.queryByText(/In nowhere/)).toBeNull();
  });

  it("puts a space's quick ask in the box, sends nothing, and keeps the space", async () => {
    draw({ pathname: "/chat/new", search: "?space=homelab", state: { draft: "Did every backup finish?" } });
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    await waitFor(() => expect(boxNow().value).toBe("Did every backup finish?"));
    expect(where()).toBe("/chat/new?space=homelab");
    expect(await screen.findByRole("button", { name: "Not in Homelab" })).toBeTruthy();
    expect(sentTo()).toEqual([]);
    expect(madeCount()).toBe(0);
  });

  it("leaves a space's blank chat for a plain one on New chat, which files the first message under no space", async () => {
    draw("/chat/new?space=homelab");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await waitFor(() => expect(where()).toBe("/chat/new"));
    fireEvent.change(boxNow(), { target: { value: "hello" } });
    fireEvent.keyDown(boxNow(), { key: "Enter" });
    await screen.findByRole("heading", { level: 1, name: "fresh" });
    const made = mocks.api.mock.calls.find(([path, init]) => path === "/sessions" && init?.method === "POST")!;
    expect((made[1] as { body: Record<string, unknown> }).body.space).toBeUndefined();
  });

  it("says so, and keeps the words, when the first message cannot make the conversation", async () => {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => (path === "/sessions" && init?.method === "POST"
      ? Promise.reject(new Error("the room is down")) : Promise.resolve(path.startsWith("/sessions?") ? [] : path === "/models/chain" ? { chain: [], answers_now: "stub-large" } : {})));
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    fireEvent.change(boxNow(), { target: { value: "still mine" } });
    fireEvent.keyDown(boxNow(), { key: "Enter" });

    expect(await screen.findByText(/could not start a conversation — the room is down/)).toBeTruthy();
    expect(where()).toBe("/chat/new");
    await waitFor(() => expect(boxNow().value).toBe("still mine"));
    expect(sentTo()).toEqual([]);
  });
});

describe("the address of a conversation that is not made", () => {
  it("is no conversation to the pane: nothing in the list is the active one", () => {
    expect(activeSession("/chat/new")).toBeUndefined();
    expect(activeSession("/chat/abc123")).toBe("abc123");
    expect(activeSession("/chat/run/t1")).toBeUndefined();
  });
});

describe("a blank chat's first words (p1)", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("offers first questions that fill the box and send nothing, and tells a phone to ask below with no Enter", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("47.5rem"), media: query, addEventListener() {}, removeEventListener() {} }));
    draw("/chat/new");
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    expect(screen.getByText("Ask below.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Help me plan my week" }));
    expect(boxNow().value).toBe("Help me plan my week");
    expect(madeCount()).toBe(0);
  });
});
