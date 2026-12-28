/* A background task's result reaches the owner wherever they are. A task that ended after its chat was
 * last on screen is UNSEEN: Today lists it, the chat's row carries a dot, and once the chat has been on screen it is neither. A result that lands
 * while the tab is hidden is said through the browser's notice when the owner said yes, naming the task and its chat and never what it found; what
 * was already there on the way in, and a report in the chat on screen, are not said again. */
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), rev: "1" }));

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => mocks.rev }));

import { markSeen, SEEN_KEY, unseenResults } from "../src/kernel/lib/backgroundResults";
import BackgroundNotices from "../src/kernel/shell/BackgroundNotices";
import { ChatRow } from "../src/surfaces/chat/ChatRow";
import { Results } from "../src/surfaces/today/Results";
import type { SessionRow, Task } from "../src/kernel/lib/turntypes";

const NOW = 1_800_000_000_000;
const task = (over: Partial<Task>): Task => ({ trace_id: "bg-1", title: "Library opening hours", status: "ok", parent_trace_id: "p-1",
  waiting: false, started: NOW - 60_000, ended: NOW - 30_000, model: null, cost: 0, ...over });
const chat = (tasks: Task[], id = "s1"): SessionRow => ({ id, title: "Plans for Saturday", updated_ms: NOW, tasks });

beforeEach(() => {
  window.localStorage.removeItem(SEEN_KEY);
  mocks.api.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("an unseen background result", () => {
  it("is listed on Today and dotted on its chat until the chat has been on screen", async () => {
    const rows = [chat([task({}), task({ trace_id: "bg-2", status: "running", ended: null }), task({ trace_id: "bg-3", waiting: true })])];
    expect(unseenResults(rows).map((r) => r.task.trace_id)).toEqual(["bg-1"]);

    render(<MemoryRouter><Results results={unseenResults(rows)} now={NOW} /><ChatRow row={rows[0]!} /></MemoryRouter>);
    const row = screen.getByRole("link", { name: /Library opening hours/ });
    expect(row.getAttribute("href")).toBe("/chat/s1?helper=bg-1");
    expect(row.textContent).toContain("In “Plans for Saturday”");
    expect(row.textContent).toContain("Done");
    expect(screen.getByTestId("chat-unseen")).toBeTruthy();

    await act(async () => { markSeen("s1", NOW); });
    expect(unseenResults(rows)).toEqual([]);
    expect(screen.queryByTestId("chat-unseen")).toBeNull();
  });
});

describe("the notice a new result earns", () => {
  it("says a result that lands while the tab is hidden, once, and never the ones already there or the chat on screen", async () => {
    const shown: { title: string; body?: string }[] = [];
    vi.stubGlobal("Notification", Object.assign(function Notice(title: string, options?: { body?: string }) { shown.push({ title, body: options?.body }); },
                                                { permission: "granted" }));
    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
    let rows: SessionRow[] = [chat([task({})]), chat([], "s2")];
    mocks.api.mockImplementation(() => Promise.resolve(rows));
    const view = render(<MemoryRouter initialEntries={["/chat/s2"]}><BackgroundNotices /></MemoryRouter>);
    await act(async () => {});
    expect(shown).toEqual([]);

    rows = [chat([task({}), task({ trace_id: "bg-new", title: "Weekend weather", status: "error", ended: NOW - 1_000 })]),
            chat([task({ trace_id: "bg-here", ended: NOW - 500 })], "s2")];
    mocks.rev = "2";
    view.rerender(<MemoryRouter initialEntries={["/chat/s2"]}><BackgroundNotices /></MemoryRouter>);
    await act(async () => {});
    expect(shown).toEqual([{ title: "Background · Weekend weather", body: "It did not finish. Its report is in “Plans for Saturday”." }]);

    mocks.rev = "3";
    view.rerender(<MemoryRouter initialEntries={["/chat/s2"]}><BackgroundNotices /></MemoryRouter>);
    await act(async () => {});
    expect(shown).toHaveLength(1);
    Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
  });
});
