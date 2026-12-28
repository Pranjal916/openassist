/* Back during a run shows the conversation in the address bar. The thread read keeps its last answer while the next read is on its way,
 * so going back from a new chat to another drew the new chat's title and question under the other's address. A read that names another conversation
 * is not drawn; the pane waits for this one's. */
import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api, stream: mocks.stream }));

import Chat from "../src/surfaces/chat/Chat";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher { observe() {} disconnect() {} unobserve() {} }

const TIDE = { id: "tide", title: "Tide pools essay", tree: [], head_id: null,
  messages: [{ id: 1, seq: 1, role: "user", content: "Write a 500-word essay about tide pools.", created_ms: 1_000 }] };

let go: (to: string) => void = () => {};
function Nav() { go = useNavigate(); return null; }

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path === "/sessions/tide") return Promise.resolve(TIDE);
    if (path === "/sessions/triage") return new Promise(() => {});   // still on its way
    return Promise.resolve({});
  });
});

describe("Back to another conversation", () => {
  it("never draws the conversation just left under the address gone back to", async () => {
    render(<TurnProvider><MemoryRouter initialEntries={["/chat/tide"]}><Nav />
      <Routes><Route path="/chat/*" element={<Chat />} /></Routes></MemoryRouter></TurnProvider>);
    await waitFor(() => expect(screen.getAllByText(/essay about tide pools/).length).toBeGreaterThan(0));
    await act(async () => { go("/chat/triage"); });
    expect(screen.queryByText(/essay about tide pools/)).toBeNull();
    expect(screen.queryByText("Tide pools essay")).toBeNull();
  });
});
