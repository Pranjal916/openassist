/* A DENY SETTLES THE PAUSE AT ONCE. The card is decided at the tap, but on a cold model the server's answer to it comes a minute later, and the chat went on saying
 * WAITING ON YOU, "Paused: ... needs your approval", "1 waiting" and "A card is waiting for you" for all of it. From the Deny the turn reads as running; a deny that did not carry the run
 * on puts the pause back as it stood. Through the real Chat, the real card and the real hook; the stream, the follow and the routes are the only doubles. */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn(), follow: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api, stream: mocks.stream, follow: mocks.follow }));

import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { forgetHistory } from "../src/kernel/shell/decisionRecords";
import Chat from "../src/surfaces/chat/Chat";

class Watcher { observe() {} disconnect() {} unobserve() {} }
type FrameHandler = (name: string, payload: unknown) => void;

const AT = new Date(2026, 10, 9, 11, 6).getTime();
/* Each case has its own run and card: the decide hold and the card's record are module state that outlives a test. */
let n = 0;
let TRACE = "";
const SAID = "Paused: write file needs your approval before it can run. It is waiting in Approvals with the exact action.";
const card = () => ({
  id: 140 + n, trace_id: TRACE, span_id: `call-${n}`, ns: "work", tool: "mcp__filesystem__write_file", rule: "plugin-ask", reason: "an Ask tool holds for you",
  requested_at: AT, input_digest: "call mcp__filesystem__write_file", risk: "irreversible", actionable: true, decided_at: null, decision: null, kind: "plugin_tool",
  plugin: "filesystem", session_id: "s1", scopes: ["once", "run"], run_title: null, parent_trace_id: null, content_sha256: "b".repeat(64), preview_verified: true,
  preview: { kind: "tool_call", tool: "write_file", action: "/mnt/docs/a.txt" }, sentence: "write a file",
});

let answer: (out: unknown) => void;

beforeEach(() => {
  n += 1;
  TRACE = `run-write-${n}`;
  vi.stubGlobal("ResizeObserver", Watcher);
  localStorage.clear();
  forgetHistory();
  mocks.api.mockReset(); mocks.stream.mockReset(); mocks.follow.mockReset();
  mocks.stream.mockImplementation(async (_p: string, _b: unknown, onFrame: FrameHandler) => {
    onFrame("accepted", { trace_id: TRACE, message_id: 1 });
    onFrame("done", { status: "needs_approval", approvals: [card()], trace_id: TRACE, output: SAID });
  });
  mocks.follow.mockResolvedValue(undefined);
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (init?.method === "POST" && /\/approvals\/\d+\/decide$/.test(path)) return new Promise((resolve) => { answer = resolve; });
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/sessions/")) {
      return Promise.resolve({ id: "s1", title: "Write the file", tree: [], head_id: 2, cost: {}, updated_ms: AT, live: { state: "paused", why: "needs_approval", trace_id: TRACE },
        messages: [{ id: 1, seq: 1, role: "user", content: "write the line", created_ms: AT - 30_000 },
                   { id: 2, seq: 2, role: "assistant", content: SAID, created_ms: AT - 20_000, status: "needs_approval", trace_id: TRACE }] });
    }
    if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
    return Promise.resolve([]);
  });
});

async function pausedAndDenied() {
  render(<TurnProvider><MemoryRouter initialEntries={["/chat/s1"]}><Routes><Route path="/chat/*" element={<Chat />} /></Routes></MemoryRouter></TurnProvider>);
  fireEvent.change(await screen.findByRole("textbox", { name: "message" }), { target: { value: "write the line" } });
  fireEvent.click(screen.getByRole("button", { name: "send" }));
  expect(await screen.findByTestId("paused-note")).toBeTruthy();
  expect(screen.queryByTestId("waiting-on-you"), "no head banner: the card's chip and the composer's line say it").toBeNull();
  expect(screen.getByTestId("card-waits")).toBeTruthy();
  fireEvent.click(await screen.findByRole("button", { name: /^Don't allow/ }));
}

describe("a Deny on a paused card while the server has not answered", () => {
  it("clears the Paused sentence, the waiting count and the foot at once, and the turn reads as running", async () => {
    await pausedAndDenied();
    await waitFor(() => expect(screen.queryByTestId("card-waits")).toBeNull());
    expect(screen.queryByTestId("paused-note")).toBeNull();
    expect(document.body.textContent).not.toMatch(/\d waiting/);
    expect(screen.getByTestId("working-line")).toBeTruthy();
  });

  it("puts the pause back as it stood when the deny did not carry the run on (it closed it, or failed)", async () => {
    await pausedAndDenied();
    await waitFor(() => expect(screen.queryByTestId("card-waits")).toBeNull());
    await act(async () => { answer({ id: 140 + n, decision: "denied", resumed: false, status: "failed", note: "the run could not be reached" }); });
    expect(await screen.findByTestId("paused-note")).toBeTruthy();
  });
});

describe("a stored card tapped away (m16)", () => {
  it("stops the composer's line at the tap, before the server's next read says the run moved on", async () => {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (init?.method === "POST" && /\/approvals\/\d+\/decide$/.test(path)) return new Promise(() => {});
      if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
      if (path.startsWith("/sessions?")) return Promise.resolve([]);
      if (path.startsWith("/sessions/")) {
        return Promise.resolve({ id: "s1", title: "Write the file", tree: [], head_id: 2, cost: {}, updated_ms: AT, live: { state: "paused", why: "needs_approval", trace_id: TRACE },
          messages: [{ id: 1, seq: 1, role: "user", content: "write the line", created_ms: AT - 30_000 },
                     { id: 2, seq: 2, role: "assistant", content: SAID, created_ms: AT - 20_000, status: "needs_approval", trace_id: TRACE }] });
      }
      if (path === "/approvals") return Promise.resolve([card()]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
      return Promise.resolve([]);
    });
    render(<TurnProvider><MemoryRouter initialEntries={["/chat/s1"]}><Routes><Route path="/chat/*" element={<Chat />} /></Routes></MemoryRouter></TurnProvider>);
    expect(await screen.findByTestId("card-waits")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: /^Don't allow/ }));
    await waitFor(() => expect(screen.queryByTestId("card-waits")).toBeNull());
  });
});
