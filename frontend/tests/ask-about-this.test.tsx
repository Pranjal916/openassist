/* What a Chat opened by router state does. `send` is Today's ask box: its words are sent once, as a typed
 * message is, and a refresh finds nothing to send. A Chat opened any other way sends nothing and carries no flag. */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { deferred } from "./fixtures/deferred";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => "",
}));

import { TurnProvider } from "../src/kernel/lib/TurnStore";
import Chat from "../src/surfaces/chat/Chat";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

const READS: Record<string, unknown> = {
  "/approvals": [], "/runs": { items: [], states: {} }, "/schedule": { history: [], jobs: [] },
  "/memory/changes": [], "/memory/pending": { path: "PENDING-HEAD.md", count: 0, held: [] }, "/connect": { items: [] },
  "/ledger": { cost: 0, by_model: [] },
};

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
    if (path === "/sessions" && init?.method === "POST") return Promise.resolve({ id: "s9" });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/sessions/")) {
      return Promise.resolve({ messages: [], title: "x", tree: [], head_id: null });
    }
    const key = Object.keys(READS).find((k) => path.startsWith(k));
    return Promise.resolve(key ? READS[key] : {});
  });
  mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
    onFrame("accepted", { trace_id: "t1", message_id: 1 });
    onFrame("done", { status: "ok", output: "done", cost: 0 });
    return Promise.resolve();
  });
});

function Where() {
  const at = useLocation();
  return <output data-testid="where">{`${at.pathname}${at.search}|${JSON.stringify(at.state)}`}</output>;
}

function open(state: unknown = null, start = "/chat") {
  return render(
    <TurnProvider>
      <MemoryRouter initialEntries={[{ pathname: start, state }]}>
        <Where />
        <Routes>
          <Route path="/chat/*" element={<Chat />} />
        </Routes>
      </MemoryRouter>
    </TurnProvider>);
}

const box = () => screen.findByRole("textbox", { name: "message" }) as Promise<HTMLTextAreaElement>;
describe("A Chat opened with `send`, from Today's ask box", () => {
  it("starts a conversation and sends the words once, as a typed message, then holds no state to resend", async () => {
    open({ send: "what is on my plate?" });
    await waitFor(() => expect(mocks.stream).toHaveBeenCalledTimes(1));
    expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ content: "what is on my plate?" });
    expect(mocks.api).toHaveBeenCalledWith("/sessions", expect.objectContaining({ method: "POST" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toMatch(/\|null$/));
    expect(mocks.stream).toHaveBeenCalledTimes(1);
  });

  it("sends nothing for words that are only spaces, and puts nothing in the box", async () => {
    open({ send: "   " });
    const area = await box();
    expect(area.value).toBe("");
    expect(mocks.stream).not.toHaveBeenCalled();
  });

  it("is the draft, not a send, for the older `draft` carrier", async () => {
    open({ draft: "a seeded question" });
    const area = await box();
    await waitFor(() => expect(area.value).toBe("a seeded question"));
    expect(mocks.stream).not.toHaveBeenCalled();
  });

  describe("under the mode the owner set, which the lever holds until it has been read", () => {
    /** `/settings` answers when the test says so; every other read answers as above. */
    function settingsAnswer() {
      const settings = deferred<unknown>();
      const rest = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string }) =>
        path === "/settings" ? settings.promise : rest(path, init));
      return settings;
    }
    const PLAN = { settings: [{ key: "chat.mode", value: "plan" }] };

    it("waits for the lever, then starts the conversation and sends the turn as plan", async () => {
      const settings = settingsAnswer();
      open({ send: "what is on my plate?" });
      // the chat is on screen and the words are held: no conversation, no turn, until the lever answers
      await box();
      expect(mocks.stream).not.toHaveBeenCalled();
      expect(mocks.api).not.toHaveBeenCalledWith("/sessions", expect.anything());
      await act(async () => { settings.resolve(PLAN); });
      await waitFor(() => expect(mocks.stream).toHaveBeenCalledTimes(1));
      expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ content: "what is on my plate?", mode: "plan" });
      const started = mocks.api.mock.calls.find(([p, init]) => p === "/sessions" && init?.method === "POST")!;
      expect((started[1] as { body: Record<string, unknown> }).body.mode).toBe("plan");
    });

    it("sends once when the lever answers with no mode in it, under the default", async () => {
      open({ send: "hello" });
      await waitFor(() => expect(mocks.stream).toHaveBeenCalledTimes(1));
      expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ content: "hello", mode: "accept_edits" });
    });

    it("puts the words in the box and sends nothing when the lever cannot be read", async () => {
      const rest = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string }) =>
        path === "/settings" ? Promise.reject(new Error("settings are down")) : rest(path, init));
      open({ send: "what is on my plate?" });
      const area = await box();
      await waitFor(() => expect(area.value).toBe("what is on my plate?"));
      expect(mocks.stream).not.toHaveBeenCalled();
      expect(mocks.api).not.toHaveBeenCalledWith("/sessions", expect.anything());
    });
  });
});
