/* Start clean lives in each chat's menu (`ThreadMenu`), not in Settings: the thread draws a line where the model's context was dropped. The route is real
 * (`POST /sessions/{id}/start-clean`); nothing here claims more than it does. Settings has no Start clean row (`settings-pages.test.tsx`). */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { Thread } from "../src/surfaces/chat/Thread";
import type { Message } from "../src/kernel/lib/turntypes";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
});

describe("the line in the thread", () => {
  const rows: Message[] = [
    { id: 1, seq: 0, role: "user", content: "first", created_ms: 1 },
    { id: 2, seq: 1, role: "assistant", content: "second", status: "ok", created_ms: 2 },
    { id: 3, seq: 2, role: "user", content: "after", created_ms: 3 },
  ];
  const draw = (cleanAfter: number | null) => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.endsWith("/children") ? { forks: [], tasks: [] } : path === "/approvals" ? [] : { items: [], total: 0 }));
    return render(
    <MemoryRouter>
      <Thread messages={rows} turns={[]} busy={false} session="c1" onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} cleanAfter={cleanAfter} />
    </MemoryRouter>);
  };

  it("is drawn after the newest message the model no longer sees, and only there", () => {
    draw(1);
    const line = screen.getByTestId("started-clean");
    expect(line.textContent).toContain("Started clean");
    expect(line.getAttribute("role")).toBe("separator");
    const text = document.body.textContent ?? "";
    expect(text.indexOf("second")).toBeLessThan(text.indexOf("Started clean"));
    expect(text.indexOf("Started clean")).toBeLessThan(text.indexOf("after"));
  });

  it("is not drawn for a conversation never started clean", () => {
    draw(null);
    expect(screen.queryByTestId("started-clean")).toBeNull();
  });
});
