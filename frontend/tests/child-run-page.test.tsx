/* A background task's run page reads as that task: its own title, never the brief's frame; what its parent asked it, word for word, and
 * what it said back, since its report is no message of the thread; and the way back opens its line in the conversation that started it. */
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

import { RunOpened } from "../src/surfaces/chat/RunOpened";

const TRACE = "t-kid";
const BRIEF = "Background task: Count memory folder notes\n\nCount the notes in the memory folder.";

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === `/runs/${TRACE}`) {
      return Promise.resolve({ trace_id: TRACE, status: "ok", raw_prompt: BRIEF, output: "**11** notes.", parent_trace_id: "t-parent", title: "Count memory folder notes",
                               conversation: { id: "c1", title: "checks" } });
    }
    if (path.endsWith("/trace")) return Promise.resolve({ contract: "trace/2", trace_id: TRACE, status: "ok", started_ts: 1, ended_ts: 2, model: "m", steps: [] });
    if (path === "/sessions/c1") return Promise.resolve({ id: "c1", messages: [] });
    return Promise.resolve([]);
  });
});

describe("a background task's run page", () => {
  it("is named by the task's title, shows what it was asked and what it said, and leads back to its line in the conversation", async () => {
    render(<MemoryRouter><RunOpened traceId={TRACE} /></MemoryRouter>);
    await act(async () => {});
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Background task · Count memory folder notes");
    expect(screen.getByTestId("child-asked").textContent).toBe(BRIEF);
    expect(screen.getByTestId("child-said").querySelector("strong")?.textContent).toBe("11");
    expect(screen.getByTestId("back-to-chat").getAttribute("href")).toBe(`/chat/c1?helper=${TRACE}`);
  });
});
