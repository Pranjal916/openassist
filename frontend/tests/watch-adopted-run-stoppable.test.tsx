/* A RUN THIS TAB ADOPTED (a reload mid-run, or another tab started it) IS A RUN THE COMPOSER CAN STOP AND STEER.
 *
 * A reload three seconds into an answer: the thread came back with the run still going and the
 * bubble streaming, but the box said Send and had no Stop, and a message typed into it was sent as a new turn: the question
 * drawn three times and a "Working · routing" row that never ended. `watch` drew the run and never raised the box's busy flag,
 * so `send` did not steer and `stop` had no run to name. Raised there now, and let go when the run's stream ends. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ stream: vi.fn(), follow: vi.fn(), api: vi.fn(), say: vi.fn() }));
vi.mock("../src/kernel/lib/said", async (real) => ({ ...(await real<Record<string, unknown>>()), say: mocks.say }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  stream: mocks.stream,
  follow: mocks.follow,
  api: mocks.api,
}));

import { TurnProvider } from "../src/kernel/lib/TurnStore";
import Chat from "../src/surfaces/chat/Chat";

class Watcher { observe() {} disconnect() {} unobserve() {} }

type FrameHandler = (name: string, payload: unknown) => void;

const AT = new Date(2026, 10, 15, 0, 18).getTime();
const ASKED = { id: 1, seq: 1, role: "user", content: "Explain how a refrigerator works", created_ms: AT - 30_000 };
const RUNNING = { id: "s1", title: "Fridge", tree: [], head_id: 1, cost: {}, updated_ms: AT, messages: [ASKED],
                  live: { state: "running", trace_id: "t-run" } };

/** The run's own stream, held open until `end()`: what a reloaded tab is handed by `follow`. */
const run: { frames?: FrameHandler; end: () => void } = { end: () => {} };

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  localStorage.clear();
  for (const mock of Object.values(mocks)) mock.mockReset();
  run.frames = undefined;
  run.end = () => {};
  mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
    run.frames = onFrame;
    onFrame("delta", { label: "answer", channel: "answer", block: "b1", text: "Coolant circulation: " });
    await new Promise<void>((resolve) => { run.end = resolve; });
  });
  mocks.api.mockImplementation((path: string) => {
    if (path === "/sessions/s1") return Promise.resolve(RUNNING);
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/approvals")) return Promise.resolve([]);
    if (path === "/runs/t-run/cancel") return Promise.resolve({});
    return Promise.resolve({});
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function open() {
  render(
    <TurnProvider>
      <MemoryRouter initialEntries={["/chat/s1"]}>
        <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
      </MemoryRouter>
    </TurnProvider>);
}

describe("a conversation reopened while its run is still going", () => {
  it("shows Stop, and Stop cancels that run", async () => {
    open();
    const stop = await screen.findByRole("button", { name: "stop this run" });
    fireEvent.click(stop);
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/runs/t-run/cancel", { method: "POST" }));
  });

  it("says what the server says of a stop the agent cannot hear yet, and nothing when it can", async () => {
    const away = "The agent is not answering right now, so it cannot hear Stop yet. Your stop is saved: the run ends as stopped as soon as the agent is back.";
    mocks.api.mockImplementation((path: string) => {
      if (path === "/sessions/s1") return Promise.resolve(RUNNING);
      if (path === "/runs/t-run/cancel") return Promise.resolve({ trace_id: "t-run", requested_ms: AT, already: false, says: away });
      if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
      if (path.startsWith("/sessions?") || path.startsWith("/approvals")) return Promise.resolve([]);
      return Promise.resolve({});
    });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "stop this run" }));
    await waitFor(() => expect(mocks.say).toHaveBeenCalledWith(away));
  });

  it("stays quiet when the stop bit", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "stop this run" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/runs/t-run/cancel", { method: "POST" }));
    expect(mocks.say).not.toHaveBeenCalled();
  });

  it("sends a message typed now into that run (a steer), not as a turn of its own", async () => {
    mocks.stream.mockImplementation(async (_path: string, _body: unknown, onFrame: FrameHandler) => {
      onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1" });
    });
    open();
    await screen.findByRole("button", { name: "stop this run" });
    const box = screen.getByRole("textbox", { name: "message" });
    fireEvent.change(box, { target: { value: "only 3 steps please" } });
    fireEvent.keyDown(box, { key: "Enter" });

    await waitFor(() => expect(mocks.stream).toHaveBeenCalledTimes(1));
    expect(mocks.stream.mock.calls[0]![0]).toBe("/sessions/s1/chat");
    // The run stayed one turn: the message is a bubble inside it, so the question is drawn once.
    expect(await screen.findAllByText("Explain how a refrigerator works")).toHaveLength(1);
    expect(screen.getAllByText("only 3 steps please")).toHaveLength(1);
    expect(screen.getAllByTestId("working-line")).toHaveLength(1);       // no second working row waiting on a run that never starts
  });

  it("gives the box back when the run ends", async () => {
    open();
    await screen.findByRole("button", { name: "stop this run" });
    await act(async () => { run.frames!("done", { status: "ok", output: "Coolant circulation: done.", trace_id: "t-run" }); run.end(); });
    await waitFor(() => expect(screen.queryByRole("button", { name: "stop this run" })).toBeNull());
    expect(screen.getByRole("button", { name: "send" })).toBeTruthy();
  });
});

describe("Stop on a thread the reader had scrolled up", () => {
  it("brings them back to the bottom, where the stopped answer is, instead of leaving it behind jump-to-latest", async () => {
    open();
    await screen.findByRole("button", { name: "stop this run" });
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => 1400, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    box.scrollTop = 900;
    fireEvent.scroll(box);
    box.scrollTop = 300;
    fireEvent.scroll(box);
    expect(await screen.findByRole("button", { name: /jump to latest/ })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "stop this run" }));

    await waitFor(() => expect(screen.queryByRole("button", { name: /jump to latest/ })).toBeNull());
    expect(box.scrollTop).toBe(1400);
  });
});
