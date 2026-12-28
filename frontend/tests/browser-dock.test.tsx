/* The browser dock: the live session's dock below the thread, and nothing when there is none.
 *
 * Rendered, not grepped: a fresh chat page shows no dock, no "planned" overlay and no control that
 * opens one (the browser is a capability that has not landed, and the page says nothing about it); a
 * staged session shows the dock.
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { useEffect } from "react";
import Chat from "../src/surfaces/chat/Chat";
import { BrowserDock as InlineDock, KeptRooms } from "../src/surfaces/chat/BrowserDock";
import { BrowserSessionProvider, useBrowserSession } from "../src/kernel/lib/browserSession";
import { scenarioNamed } from "../src/dev/replay/scenarios";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/sessions/")) {
      return Promise.resolve({ messages: [], title: "x", tree: [], head_id: null });
    }
    return Promise.resolve({});
  });
});

function freshChat() {
  return render(
    <TurnProvider>
      <MemoryRouter initialEntries={["/chat"]}>
        <Chat />
      </MemoryRouter>
    </TurnProvider>,
  );
}

describe("a fresh chat page", () => {
  it("shows no browser dock and no control that opens one", async () => {
    freshChat();
    // The page has drawn its head (what it is called is the header's own test, `chat-header.test.tsx`).
    await screen.findAllByRole("heading", { level: 1 });
    expect(screen.queryByRole("button", { name: /browser/i })).toBeNull();
    expect(screen.queryByRole("dialog", { name: "browser session" })).toBeNull();
    expect(screen.queryByTestId("browser-dock")).toBeNull();
  });
});

describe("the inline dock", () => {
  it("renders a live session when one exists", () => {
    // The control for "closed by default": the same component with a session shows it.
    const step = scenarioNamed("browser")?.browser?.find((s) => s.action === "session");
    expect(step && step.action === "session").toBe(true);
    function Seed() {
      const { dispatch } = useBrowserSession();
      useEffect(() => {
        if (step && step.action === "session") dispatch({ type: "session", session: step.session });
      }, [dispatch]);
      return null;
    }
    render(
      <BrowserSessionProvider>
        <Seed />
        <InlineDock />
      </BrowserSessionProvider>,
    );
    expect(screen.getByTestId("browser-dock")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop" }).className, "Stop is a neutral button, as the prototype draws every Stop").not.toMatch(/stop/);
  });
});

/* A plugin's room kept for the chat (`docs/specs/browser.md`): a chip by the composer says it is open and closes it. */
describe("a kept room's chip", () => {
  const rows = [{ plugin: "browser", room: "r1", up_s: 30, busy: false, runtime: "runc", memory_bytes: null, chat: "c1" },
    { plugin: "browser", room: "r2", up_s: 30, busy: false, runtime: "runc", memory_bytes: null, chat: "c2" },
    { plugin: "widgets", room: "r3", up_s: 30, busy: false, runtime: "runc", memory_bytes: null, chat: "" }];

  it("names this chat's kept room alone, and Close stops it", async () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/rooms?stats=0" ? rows : path === "/plugins" ? [{ name: "browser", title: "Browser" }] : { closed: "r1" }));
    render(<KeptRooms session="c1" />);
    const chip = await screen.findByTestId("kept-room");
    expect(chip.textContent).toContain("Browser open");
    expect(screen.getAllByTestId("kept-room")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/rooms/r1", { method: "DELETE" }));
  });

  it("draws nothing for a chat with no kept room", async () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/rooms?stats=0" ? rows : []));
    render(<KeptRooms session="c9" />);
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/rooms?stats=0"));
    expect(screen.queryByTestId("kept-room")).toBeNull();
  });

  /* Each read has the broker sample every live room: a chat with no kept room reads once when it opens and once per turn end, and polls only while one is kept. */
  it("polls only while a room is kept for the chat, and reads again when a turn ends", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); });
    const wait = (ms: number) => act(async () => { vi.advanceTimersByTime(ms); for (let i = 0; i < 5; i += 1) await Promise.resolve(); });
    try {
      let live = rows.filter((row) => row.chat !== "c9");
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/rooms?stats=0" ? live : []));
      const reads = () => mocks.api.mock.calls.filter(([path]) => path === "/rooms?stats=0").length;
      const { rerender } = render(<KeptRooms session="c9" busy={false} />);
      await settle();
      expect(reads()).toBe(1);
      await wait(60_000);
      expect(reads()).toBe(1);
      rerender(<KeptRooms session="c9" busy />);
      live = [...live, { ...rows[0]!, room: "r9", chat: "c9" }];      // the turn kept a browser room
      rerender(<KeptRooms session="c9" busy={false} />);
      await settle();
      expect(screen.getByTestId("kept-room")).toBeTruthy();
      expect(reads()).toBe(2);
      await wait(15_000);
      expect(reads()).toBe(3);
      live = live.filter((row) => row.chat !== "c9");                // it idled out
      await wait(15_000);
      expect(screen.queryByTestId("kept-room")).toBeNull();
      const settled = reads();
      await wait(60_000);
      expect(reads()).toBe(settled);
    } finally {
      vi.useRealTimers();
    }
  });
});
