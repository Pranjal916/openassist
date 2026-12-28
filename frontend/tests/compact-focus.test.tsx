/* `/compact keep the invoice numbers` posts the words after the command as the focus of the summary, and `/compact` alone posts none. The words are never sent as a chat message. */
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
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

const SESSION = "abc123";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path === `/sessions/${SESSION}/compact`) return Promise.resolve({ compacted: false, before: 10, after: 10, trigger: "manual", reason: "nothing to compact" });
    return Promise.resolve({});
  });
});

async function send(text: string) {
  render(
    <TurnProvider>
      <MemoryRouter initialEntries={[`/chat/${SESSION}`]}>
        <Routes><Route path="/chat/:sessionId" element={<Chat />} /></Routes>
      </MemoryRouter>
    </TurnProvider>,
  );
  const box = await screen.findByRole("textbox", { name: "message" });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
}

const compactCalls = () => mocks.api.mock.calls.filter(([path]) => path === `/sessions/${SESSION}/compact`);

describe("/compact with a focus", () => {
  it("posts the words after the command as the focus, and nothing as a message", async () => {
    await send("/compact keep the invoice numbers");
    await waitFor(() => expect(compactCalls()).toHaveLength(1));
    expect(compactCalls()[0][1]).toMatchObject({ method: "POST", body: { instructions: "keep the invoice numbers" } });
    expect(mocks.stream).not.toHaveBeenCalled();
  });

  it("posts no focus for the bare command", async () => {
    await send("/compact");
    await waitFor(() => expect(compactCalls()).toHaveLength(1));
    expect(compactCalls()[0][1]).toMatchObject({ method: "POST" });
    expect(compactCalls()[0][1].body?.instructions ?? "").toBe("");
  });
});
