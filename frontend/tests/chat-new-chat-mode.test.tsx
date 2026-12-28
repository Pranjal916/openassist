/* THE MODE PICKED IN A NEW CHAT, BEFORE ITS FIRST MESSAGE, IS THE MODE IT IS MADE IN. A New chat has no row until it is sent, so the pick is
 * held on the page and rides with the first message: the conversation is stored under it, the first turn is sent under it, and the control still
 * shows it once the stored conversation is read back. Picking nothing leaves the owner's default (the `chat.mode` lever). A reload before sending
 * starts again from the default: the pick lived on the page, and the control shows the default it fell back to. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

let stored: string | undefined;
/** The owner's default, and the `/settings` answer: given at once unless a test holds it back. */
let lever = "accept_edits";
let settings: () => Promise<unknown>;
beforeEach(() => {
  stored = undefined;
  lever = "accept_edits";
  settings = () => Promise.resolve({ settings: [{ key: "chat.mode", value: lever }] });
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: { mode?: string } }) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path === "/settings") return settings();
    if (path === "/sessions" && init?.method === "POST") { stored = init.body?.mode; return Promise.resolve({ id: "fresh" }); }
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/sessions/old")) {
      return Promise.resolve({ id: "old", title: "old", messages: [{ id: 1, seq: 1, role: "user", content: "hi" }], tree: [], head_id: null, cost: {}, updated_ms: Date.now(), mode: "plan" });
    }
    if (path.startsWith("/sessions/")) {
      return Promise.resolve({ id: "fresh", title: "fresh", messages: [], tree: [], head_id: null, cost: {}, updated_ms: Date.now(), mode: stored ?? lever });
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

function draw(entry = "/chat/new") {
  return render(
    <TurnProvider>
      <MemoryRouter initialEntries={[entry]}>
        <SessionRail />
        <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
      </MemoryRouter>
    </TurnProvider>);
}

const box = () => screen.getByRole("textbox", { name: "message" }) as HTMLTextAreaElement;
const pressed = () => screen.getAllByRole("button", { pressed: true }).map((b) => b.textContent).filter((t) => ["Manual", "Accept edits", "Plan", "Auto"].includes(t || ""));
const turnModes = () => mocks.stream.mock.calls.map(([, body]) => (body as { mode?: string }).mode);
const button = (name: string) => screen.getAllByRole("button").find((b) => b.textContent === name)!;

describe("a mode picked in a New chat before its first message", () => {
  it("is the mode the conversation is stored under, the first turn is sent under, and the control keeps showing", async () => {
    draw();
    await waitFor(() => expect(pressed()).toEqual(["Accept edits"]));
    fireEvent.click(button("Manual"));
    expect(pressed()).toEqual(["Manual"]);
    fireEvent.change(box(), { target: { value: "tidy the notes" } });
    fireEvent.keyDown(box(), { key: "Enter" });

    await waitFor(() => expect(turnModes()).toHaveLength(1));
    expect(stored).toBe("manual");
    expect(turnModes()).toEqual(["manual"]);
    await screen.findByRole("heading", { level: 1, name: "fresh" });
    await waitFor(() => expect(pressed()).toEqual(["Manual"]));
  });

  it("holds when the New chat is opened from another conversation in another mode", async () => {
    draw("/chat/old");
    await screen.findByRole("heading", { level: 1, name: "old" });
    await waitFor(() => expect(pressed()).toEqual(["Plan"]));
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    await waitFor(() => expect(pressed()).toEqual(["Accept edits"]));
    fireEvent.click(button("Manual"));
    fireEvent.change(box(), { target: { value: "tidy the notes" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(turnModes()).toHaveLength(1));
    expect(stored).toBe("manual");
    expect(turnModes()).toEqual(["manual"]);
    await screen.findByRole("heading", { level: 1, name: "fresh" });
    await waitFor(() => expect(pressed()).toEqual(["Manual"]));
  });

  it("left alone, is the owner's default", async () => {
    draw();
    await waitFor(() => expect(pressed()).toEqual(["Accept edits"]));
    fireEvent.change(box(), { target: { value: "tidy the notes" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(turnModes()).toHaveLength(1));
    expect(stored).toBe("accept_edits");
    expect(turnModes()).toEqual(["accept_edits"]);
  });

  it("is not kept across a reload before sending: the page starts again from the default, and the control shows it", async () => {
    const first = draw();
    await waitFor(() => expect(pressed()).toEqual(["Accept edits"]));
    fireEvent.click(button("Plan"));
    expect(pressed()).toEqual(["Plan"]);
    first.unmount();
    draw();
    await waitFor(() => expect(pressed()).toEqual(["Accept edits"]));
  });

  /* The control's first draw is "Accept edits" before `/settings` answers, so these hold the answer back and pick first: a late lever must not undo a pick. */
  const WIRE: Record<string, string> = { Manual: "manual", "Accept edits": "accept_edits", Auto: "auto" };
  for (const [default_, pick] of [["manual", "Accept edits"], ["accept_edits", "Manual"], ["plan", "Auto"]] as const) {
    it(`holds a pick of ${pick} made before the lever (${default_}) answers`, async () => {
      lever = default_;
      let answer: () => void = () => {};
      settings = () => new Promise((resolve) => { answer = () => resolve({ settings: [{ key: "chat.mode", value: lever }] }); });
      draw();
      await screen.findByRole("textbox", { name: "message" });
      fireEvent.click(button(pick));
      answer();
      await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => path === "/settings")).toBe(true));
      await new Promise((r) => setTimeout(r, 20));
      expect(pressed()).toEqual([pick]);
      fireEvent.change(box(), { target: { value: "tidy the notes" } });
      fireEvent.keyDown(box(), { key: "Enter" });
      await waitFor(() => expect(turnModes()).toHaveLength(1));
      expect(stored).toBe(WIRE[pick]);
      expect(turnModes()).toEqual([WIRE[pick]]);
    });
  }

  it("a New chat opened from a conversation in another mode shows the default, not that conversation's mode", async () => {
    lever = "manual";
    draw("/chat/old");
    await screen.findByRole("heading", { level: 1, name: "old" });
    await waitFor(() => expect(pressed()).toEqual(["Plan"]));
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await screen.findByRole("heading", { level: 1, name: "New chat" });
    await waitFor(() => expect(pressed()).toEqual(["Manual"]));
  });
});
