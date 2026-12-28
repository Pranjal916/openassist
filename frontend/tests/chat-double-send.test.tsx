/* A double click on Send must not land on Stop. Send turns into Stop under the pointer, so the second
 * click of a double click stopped the run it had just started, nothing was stored, and the words were gone. Stop now
 * ignores a press for a moment after a send from the box, and a stop that lands before the run named itself puts the
 * words back in the box. Fake timers, as `chat-escape-stops.test.tsx` explains. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, Link, useLocation } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { flushSync } from "react-dom";
import Chat from "../src/surfaces/chat/Chat";
import { STOP_ARMS_MS } from "../src/surfaces/chat/Composer";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { STOPPED_EARLY_SETTLE_MS } from "../src/kernel/lib/useChatTurn";
import { ApiError } from "../src/kernel/lib/api";
import { Menu } from "../src/kernel/ui/Menu";
import TurnInspector from "../src/surfaces/chat/TurnInspector";
import { ESC_AGAIN_MS, useEscapeStops } from "../src/surfaces/chat/useEscapeStops";
import type { Turn } from "../src/kernel/lib/turntypes";
import { SessionRail } from "../src/surfaces/chat/SessionRail";
import { activeSession } from "../src/surfaces/chat/SessionRow";
import refusal from "./fixtures/wire/refusal.json";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));

class Watcher { observe() {} disconnect() {} unobserve() {} }
type FrameHandler = (name: string, payload: unknown) => void;
let aborted = 0;
/* What the thread holds (`/sessions/{id}`), and what the server took under the id of the LAST POST (`/sessions/{id}/sent/{client_msg_id}`): the
   page asks the second after an early stop, by that id alone. */
let held: { messages: unknown[]; live: unknown } = { messages: [], live: null };
let took: unknown = null;
const lastPostedId = () => (mocks.stream.mock.calls.at(-1)?.[1] as { client_msg_id?: string } | undefined)?.client_msg_id;

function streamThatNames(named: boolean) {
  mocks.stream.mockImplementation(
    (_path: string, _body: unknown, onFrame: FrameHandler, signal: AbortSignal) => {
      if (named) onFrame("accepted", { trace_id: "t1", message_id: 1 });
      return new Promise((_resolve, reject) => {
        signal.addEventListener("abort", () => { aborted += 1; reject(new DOMException("aborted", "AbortError")); });
      });
    });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("ResizeObserver", Watcher);
  aborted = 0;
  held = { messages: [], live: null };
  took = null;
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.includes("/sent/")) {
      return took && path.endsWith(`/sent/${lastPostedId()}`) ? Promise.resolve(took) : Promise.reject(new ApiError(404, "not_sent"));
    }
    if (path.startsWith("/sessions/")) return Promise.resolve({ id: "s1", title: "x", tree: [], head_id: null, ...held });
    return Promise.resolve({});
  });
  streamThatNames(true);
});

afterEach(() => { vi.useRealTimers(); });

beforeAll(async () => {
  await Promise.all([import("../src/surfaces/chat/Thread"), import("../src/kernel/ui/MenuPanel")]);
});

async function mountChat() {
  await act(async () => {
    render(<TurnProvider><MemoryRouter initialEntries={["/chat/s1"]}><Chat /></MemoryRouter></TurnProvider>);
    await vi.advanceTimersByTimeAsync(0);
  });
  return screen.getByLabelText("message") as HTMLTextAreaElement;
}

const cancels = () => mocks.api.mock.calls.filter(([path]) => path === "/runs/t1/cancel").length;

describe("a double press on Send", () => {
  it("two fast clicks send once and do not stop the run", async () => {
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "tide pools, please" } });
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "send" }));
      await vi.advanceTimersByTimeAsync(80);
    });
    // The second click lands on Stop, which now stands where Send was.
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "stop this run" }));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mocks.stream).toHaveBeenCalledTimes(1);
    expect(cancels()).toBe(0);
    expect(aborted).toBe(0);
    expect((screen.getByRole("button", { name: "stop this run" }) as HTMLButtonElement).disabled).toBe(false);
    // A real stop a moment later still works.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(STOP_ARMS_MS);
      fireEvent.click(screen.getByRole("button", { name: "stop this run" }));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(cancels()).toBe(1);
  });

  it("Enter twice sends once", async () => {
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "tide pools, please" } });
      fireEvent.keyDown(box, { key: "Enter" });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mocks.stream).toHaveBeenCalledTimes(1);
    expect(cancels()).toBe(0);
    expect(box.value).toBe("");
  });

  it("a stop before the run named itself puts the words back in the box", async () => {
    streamThatNames(false);
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "tide pools, please" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(STOP_ARMS_MS + 10);
    });
    expect(box.value).toBe("");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "stop this run" }));
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    expect(aborted).toBe(1);
    expect(box.value).toBe("tide pools, please");
    expect(screen.queryByText(/stream was cut/)).toBeNull();
  });

  it("send A, type B, stop early: A comes back after B, and neither is lost", async () => {
    streamThatNames(false);
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "AAA first message" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(STOP_ARMS_MS + 10);
    });
    await act(async () => {
      fireEvent.change(box, { target: { value: "BBB next words" } });
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /stop this run|interrupt/ }));
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    expect(aborted).toBe(1);
    expect(box.value).toBe("BBB next words\nAAA first message");
  });

  it("Esc right after Enter, when the server already took the message: it stays on the page as sent and stopped, and its run is cancelled", async () => {
    streamThatNames(false);
    took = { trace_id: "t1", message_id: 7, started: true, live: "running" };
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "delete the old backups" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(50);
    });
    await act(async () => {
      // Esc twice: the first press only says that the next one stops.
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.keyDown(window, { key: "Escape" });
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    expect(aborted).toBe(1);
    expect(cancels()).toBe(1);
    expect(box.value).toBe("");
    expect(screen.getAllByText("delete the old backups").length).toBeGreaterThan(0);
    expect(document.body.textContent).toMatch(/stopped/);
  });

  it("Esc right after Enter, when the server took nothing: the words go back in the box, and the foot says so", async () => {
    streamThatNames(false);
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "delete the old backups" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(50);
    });
    await act(async () => {
      // Esc twice: the first press only says that the next one stops.
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.keyDown(window, { key: "Escape" });
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    expect(aborted).toBe(1);
    expect(cancels()).toBe(0);
    expect(box.value).toBe("delete the old backups");
    expect(screen.getByTestId("stopped-early").textContent, "and says so (m7)").toBe("Stopped before it started — your message is back in the box.");
  });

  it("an earlier message with the same words does not answer for this one: the server never took it, so the words go back in the box", async () => {
    streamThatNames(false);
    // The thread's last question has these very words, from a send a moment ago, and its run is live: the bug read that as this send held.
    held = { messages: [{ id: 7, seq: 1, role: "user", content: "yes", created_ms: Date.now() }],
             live: { trace_id: "t1", state: "running", asked_id: 7 } };
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "yes" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(50);
    });
    await act(async () => {
      // Esc twice: the first press only says that the next one stops.
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.keyDown(window, { key: "Escape" });
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    expect(aborted).toBe(1);
    expect(cancels()).toBe(0);
    expect(box.value).toBe("yes");
  });

  it("the page asks what the server took by the id its POST carried", async () => {
    streamThatNames(false);
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "yes" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(50);
    });
    await act(async () => {
      // Esc twice: the first press only says that the next one stops.
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.keyDown(window, { key: "Escape" });
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    const id = lastPostedId();
    expect(id).toBeTruthy();
    expect(mocks.api.mock.calls.map(([path]) => path).filter((path) => String(path).includes("/sent/"))).toEqual([expect.stringMatching(new RegExp(`^/sessions/[^/]+/sent/${id}$`))]);
  });

  it("a different message sent inside the window is not swallowed: it stays in the box and says it is not sent yet", async () => {
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "one" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(300);
    });
    await act(async () => {
      fireEvent.change(box, { target: { value: "two" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(box.value).toBe("two");
    expect(screen.getByTestId("not-sent-yet").textContent).toMatch(/Not sent yet/);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(STOP_ARMS_MS);
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.queryByTestId("not-sent-yet")).toBeNull();
    expect(box.value).toBe("");
  });
});

describe("escape stops", () => {
  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  type FrameHandler = (name: string, payload: unknown) => void;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockReset();
    mocks.stream.mockReset();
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
    /* A replayed streaming run: it says part of an answer, then waits until it is aborted. */
    mocks.stream.mockImplementation(
      (_path: string, _body: unknown, onFrame: FrameHandler, signal: AbortSignal) => {
        onFrame("accepted", { trace_id: "t1", message_id: 1 });
        onFrame("delta", { label: "answer", channel: "answer", block: "b1", text: "The spec sheet lists " });
        return new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        });
      });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /* The page lazy-loads its transcript and the menu its panel. A dynamic import resolves on real
   * module I/O, which fake timers cannot advance, so warm the module cache once: after that
   * `lazy()` settles on a microtask and `advanceTimersByTimeAsync(0)` is enough. */
  beforeAll(async () => {
    await Promise.all([
      import("../src/surfaces/chat/Thread"),
      import("../src/kernel/ui/MenuPanel"),
      import("../src/surfaces/chat/TurnInspector"),
    ]);
  });

  /* Mount the page and let its first fetches settle, all inside one act. */
  async function mountChat() {
    await act(async () => {
      render(
        <TurnProvider>
          <MemoryRouter initialEntries={["/chat/s1"]}>
            <Chat />
          </MemoryRouter>
        </TurnProvider>,
      );
      await vi.advanceTimersByTimeAsync(0);
    });
    return screen.getByLabelText("message");
  }

  async function startRun() {
    const box = await mountChat();
    await act(async () => {
      fireEvent.change(box, { target: { value: "what did the spec sheet say?" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(0);
    });
    screen.getByRole("button", { name: "stop this run" });
    return box;
  }

  const TURN: Turn = {
    key: 1, startedMs: 1_000, session: "s1", prompt: "q", output: "a", trace: [],
    state: "done", approvals: [], spent: 0, tokensIn: 0, tokensOut: 0, cacheRead: 0,
    model: "m", local: true, traceId: "t1", steps: [],
  };

  /* The real inspector and the real menu under the page's one Escape hook. The inspector closes
   * synchronously (flushSync), as React 19's microtask commit does before the window listener
   * runs, so the dialog is already gone when the hook looks. */
  function EscapeHarness({ stop, waiting = false, card = false }: { stop: () => void; waiting?: boolean; card?: boolean }) {
    const [open, setOpen] = useState(false);
    const armed = useEscapeStops(true, false, stop, waiting);
    return (
      <>
        {armed ? <p>Press Esc again</p> : null}
        {card ? <section data-testid="approval-sheet">a helper's card</section> : null}
        <textarea aria-label="message" />
        <button type="button" onClick={() => setOpen(true)}>open inspector</button>
        <Menu label="actions for row" items={[{ key: "r", label: "rename", onSelect: () => {} }]} />
        {open ? <TurnInspector turn={TURN} onClose={() => flushSync(() => setOpen(false))} /> : null}
      </>
    );
  }

  const cancels = () => mocks.api.mock.calls.filter(
    ([path]) => path === "/runs/t1/cancel").length;

  /* Two presses inside the window, as an owner who means it presses them. */
  async function pressTwice(target: Element) {
    for (let i = 0; i < 2; i += 1) {
      await act(async () => {
        fireEvent.keyDown(target, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
    }
  }

  describe("Escape on the chat page", () => {
    it("says so on the first press, stops on the second, and keeps the partial answer", async () => {
      await startRun();
      expect(screen.getByText("Esc twice stops")).toBeTruthy();
      screen.getByText(/The spec sheet lists/);
      await act(async () => {
        fireEvent.keyDown(window, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(cancels()).toBe(0);
      expect(screen.getByTestId("esc-again").textContent).toBe("Press Esc again to stop");
      // Left alone, the first press lapses: the next one arms again and stops nothing.
      await act(async () => { await vi.advanceTimersByTimeAsync(ESC_AGAIN_MS + 1); });
      expect(screen.queryByTestId("esc-again")).toBeNull();
      await act(async () => {
        fireEvent.keyDown(window, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(cancels()).toBe(0);
      await act(async () => {
        fireEvent.keyDown(window, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(cancels()).toBe(1);
      const stop = screen.getByRole("button", { name: "stop this run" }) as HTMLButtonElement;
      expect(stop.disabled).toBe(true);
      expect(screen.getByText(/The spec sheet lists/)).toBeTruthy();
      // More presses while it is stopping ask for nothing more.
      await pressTwice(document.body);
      expect(cancels()).toBe(1);
    });

    it("leaves a real open menu to close itself, and stops on the next two presses", async () => {
      const stop = vi.fn();
      render(<EscapeHarness stop={stop} />);
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "actions for row" }));
        await vi.advanceTimersByTimeAsync(0);
      });
      const first = screen.getByRole("menuitem", { name: "rename" });
      expect(document.activeElement).toBe(first);
      await act(async () => {
        fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.queryByRole("menu")).toBeNull();
      expect(stop).not.toHaveBeenCalled();
      expect(screen.queryByText("Press Esc again")).toBeNull();
      await pressTwice(document.body);
      expect(stop).toHaveBeenCalledTimes(1);
    });

    it("leaves the real turn inspector to close itself, and stops on the next two presses", async () => {
      const stop = vi.fn();
      render(<EscapeHarness stop={stop} />);
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "open inspector" }));
        await vi.advanceTimersByTimeAsync(0);
      });
      screen.getByRole("dialog");
      await act(async () => {
        fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(stop).not.toHaveBeenCalled();
      await pressTwice(document.body);
      expect(stop).toHaveBeenCalledTimes(1);
    });

    it("closes the inspector first when the press comes from the box, and arms nothing", async () => {
      const stop = vi.fn();
      render(<EscapeHarness stop={stop} />);
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "open inspector" }));
        await vi.advanceTimersByTimeAsync(0);
      });
      await act(async () => {
        fireEvent.keyDown(screen.getByLabelText("message"), { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.queryByText("Press Esc again")).toBeNull();
      expect(stop).not.toHaveBeenCalled();
    });

    it("never stops a run that waits on a card, however often it is pressed", async () => {
      for (const props of [{ waiting: true }, { card: true }]) {
        const stop = vi.fn();
        const { unmount } = render(<EscapeHarness stop={stop} {...props} />);
        await pressTwice(document.body);
        await pressTwice(document.body);
        expect(stop).not.toHaveBeenCalled();
        expect(screen.queryByText("Press Esc again")).toBeNull();
        unmount();
      }
    });

    it("leaves an edit or rename field to cancel itself", async () => {
      await startRun();
      const field = document.createElement("textarea");
      document.body.appendChild(field);
      await act(async () => {
        fireEvent.keyDown(field, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(cancels()).toBe(0);
      field.remove();
    });

    it("does nothing when no turn is running", async () => {
      await mountChat();
      await act(async () => {
        fireEvent.keyDown(window, { key: "Escape" });
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(mocks.stream).not.toHaveBeenCalled();
      expect(cancels()).toBe(0);
    });
  });
});

/* Mounted under `/chat/*` as the shell mounts it, so the address a first message makes (`/chat/<id>`) is this chat's. */
async function mountRouted(start: string) {
  await act(async () => {
    render(<TurnProvider><MemoryRouter initialEntries={[start]}>
      <Link to="/chat/s2">other chat</Link><Link to="/chat/new">new chat</Link><Routes><Route path="/chat/*" element={<Chat />} /></Routes>
    </MemoryRouter></TurnProvider>);
    await vi.advanceTimersByTimeAsync(0);
  });
  return screen.getByLabelText("message") as HTMLTextAreaElement;
}

describe("what the box says belongs to the chat it was said in", () => {
  it("Stopped before it started does not follow the owner into another chat", async () => {
    streamThatNames(false);
    const box = await mountRouted("/chat/s1");
    await act(async () => {
      fireEvent.change(box, { target: { value: "delete the old backups" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(50);
    });
    await act(async () => {
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.keyDown(window, { key: "Escape" });
      await vi.advanceTimersByTimeAsync(STOPPED_EARLY_SETTLE_MS + 10);
    });
    expect(screen.getByTestId("stopped-early")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("other chat")); await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByLabelText("message")).toBeTruthy();
    expect(screen.queryByTestId("stopped-early")).toBeNull();
  });

  it("a New chat pressed while the first message's turn runs is blank, not the last chat's question", async () => {
    const posted = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) =>
      (path === "/sessions" && init?.method === "POST" ? Promise.resolve({ id: "s1" }) : posted(path, init)));
    const box = await mountRouted("/chat/new");
    await act(async () => {
      fireEvent.change(box, { target: { value: "plan the track layout" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(mocks.stream).toHaveBeenCalledTimes(1);
    await act(async () => { fireEvent.click(screen.getByText("new chat")); await vi.advanceTimersByTimeAsync(0); });
    expect(screen.queryByText("plan the track layout")).toBeNull();
    expect(screen.getByText("Nothing said yet.")).toBeTruthy();
  });
});

describe("a run paused for something no card asks (a key gone, an answer)", () => {
  it("says what it waits for in one line with the way to fix it, read from the stored run so a reload says it too", async () => {
    held = { messages: [{ id: 3, seq: 1, role: "user", content: "check my calendar", created_ms: Date.now() }],
             live: { trace_id: "t9", state: "paused", why: "needs_key" } };
    await mountRouted("/chat/s1");
    const line = screen.getByTestId("paused-for");
    expect(line.textContent).toContain("a key it needs has gone");
    expect(within(line).getByRole("link", { name: "Add it in the Vault" }).getAttribute("href")).toBe("/vault");
    expect(screen.getByTestId("run-state").getAttribute("data-state")).toBe("waiting");
    expect(screen.queryByTestId("card-waits")).toBeNull();
  });

  it("an answer it waits for links to the run", async () => {
    held = { messages: [], live: { trace_id: "t9", state: "paused", why: "needs_you" } };
    await mountRouted("/chat/s1");
    const line = screen.getByTestId("paused-for");
    expect(line.textContent).toContain("waiting on you");
    expect(within(line).getByRole("link", { name: "Open the run" }).getAttribute("href")).toBe("/chat/run/t9");
  });
});
