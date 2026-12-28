/* Rows of Decided today that said nothing — "web_fetch · web_fetch" and "Turn on a task" — name their target, as the file-write rows do. */
import { describe, expect, it } from "vitest";

import type { Approval } from "../src/kernel/lib/approvaltypes";
import { decidedTitle } from "../src/surfaces/approvals/words";

describe("a decided row's title", () => {
  it("names what a call held only by its tool name was for", () => {
    const row = { id: 1, tool: "web_fetch", input_digest: "https://example.com/page", decision: "denied" } as Approval;
    expect(decidedTitle(row, [])).toBe("web_fetch: https://example.com/page");
  });

  it("reads a fetch card's arguments for its address, never drawing them as JSON", () => {
    const row = { id: 3, tool: "web_fetch", input_digest: '{"prompt": "What does it say?", "url": "https://example.com"}', decision: "denied" } as Approval;
    expect(decidedTitle(row, [])).toBe("web_fetch: https://example.com");
  });

  it("names the task a withdrawn switch-on card was for, from its own card's trace", () => {
    const row = { id: 2, kind: "task_create", tool: "task", trace_id: "task-create:stretch_reminder", decision: "withdrawn" } as Approval;
    expect(decidedTitle(row, [])).toBe("Turn on the task “Stretch reminder”");
  });
});
