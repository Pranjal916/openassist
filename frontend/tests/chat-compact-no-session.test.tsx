/* `/compact` with no conversation open says it needs one, instead of doing nothing. */
import { fireEvent, render, screen } from "@testing-library/react";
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
    return Promise.resolve({});
  });
});

describe("/compact with no open conversation", () => {
  it("shows a notice naming the need, and posts nothing", async () => {
    render(
      <TurnProvider>
        <MemoryRouter initialEntries={["/chat"]}>
          <Routes><Route path="/chat" element={<Chat />} /></Routes>
        </MemoryRouter>
      </TurnProvider>,
    );
    const box = await screen.findByRole("textbox", { name: "message" });
    fireEvent.change(box, { target: { value: "/compact" } });
    fireEvent.keyDown(box, { key: "Enter" });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/open conversation/);
    expect(mocks.api.mock.calls.some(([p]) => String(p).includes("/compact"))).toBe(false);
    expect(mocks.stream).not.toHaveBeenCalled();
  });
});
