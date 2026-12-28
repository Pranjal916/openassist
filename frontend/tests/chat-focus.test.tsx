/* Focus follows the owner between the list and a conversation (`Chat.tsx`): a conversation opened from the list takes
 * focus on its title, one this tab just made by sending its first message does not (the caret is in the box), and
 * coming BACK to that one from the list does, like any other. The last is the case a stale "made here" got wrong. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));

import Chat from "../src/surfaces/chat/Chat";
import { SessionRail } from "../src/surfaces/chat/SessionRail";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher { observe() {} disconnect() {} unobserve() {} }

const TITLES: Record<string, string> = { s9: "first words", s1: "other chat" };

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path === "/sessions" && init?.method === "POST") return Promise.resolve({ id: "s9" });
    if (path.startsWith("/sessions?")) {
      return Promise.resolve(Object.entries(TITLES).map(([id, title]) => ({ id, title, messages: 2, updated_ms: Date.now() })));
    }
    if (path.startsWith("/sessions/")) {
      const id = path.split("/")[2]!;
      return Promise.resolve({ id, title: TITLES[id], messages: [], tree: [], head_id: null, cost: {}, updated_ms: Date.now() });
    }
    return Promise.resolve({});
  });
  mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
    onFrame("accepted", { trace_id: "t1", message_id: 1 });
    onFrame("done", { status: "ok", output: "done", cost: 0 });
    return Promise.resolve();
  });
});

describe("focus on opening a conversation", () => {
  it("is not taken by a conversation this tab made by sending, is taken by another opened from the list, and by the first when it is gone back to", async () => {
    render(
      <TurnProvider>
        <MemoryRouter initialEntries={["/chat"]}>
          {/* The shell's pane, beside the room: the list the owner opens a conversation from. */}
          <SessionRail />
          <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
        </MemoryRouter>
      </TurnProvider>);

    // Sent from the empty page: a conversation is made and opened, and focus stays where the owner was typing.
    const box = await screen.findByRole("textbox", { name: "message" });
    box.focus();
    fireEvent.change(box, { target: { value: "first words" } });
    fireEvent.keyDown(box, { key: "Enter" });
    const first = await screen.findByRole("heading", { level: 1, name: "first words" });
    expect(document.activeElement, "the made conversation takes no focus").not.toBe(first);

    // Another one from the list: its title takes focus once its thread has loaded.
    const toOther = await screen.findByRole("link", { name: /other chat/ });
    toOther.focus();                      // a real click puts focus on the link first
    fireEvent.click(toOther);
    const other = await screen.findByRole("heading", { level: 1, name: "other chat" });
    await waitFor(() => expect(document.activeElement).toBe(other));

    // And back to the first from the list: it was made here once, and that is no longer true of this visit.
    const toFirst = await screen.findByRole("link", { name: /first words/ });
    toFirst.focus();
    fireEvent.click(toFirst);
    const again = await screen.findByRole("heading", { level: 1, name: "first words" });
    await waitFor(() => expect(document.activeElement).toBe(again));
  });
});
