/* No card said when it would close. A card says its deadline (`Approval.expires_at`, the server's) and
 * is withdrawn where it stood when it passes: expired, nothing ran, and nothing left to tap. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: vi.fn(() => new Promise(() => {})) }));

import { expiresWords } from "../src/kernel/lib/expiry";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";

const row = (expires: number) => ({
  id: 81, trace_id: "t-exp", span_id: "call-exp", ns: "work", tool: "bash", rule: "irreversible-needs-approval", reason: "irreversible",
  requested_at: expires - 24 * 3600_000, expires_at: expires, input_digest: "make release", preview: { kind: "tool_call", tool: "bash", action: "make release" },
  risk: "irreversible", actionable: true, decided_at: null, decision: null, content_sha256: "e".repeat(64), scopes: ["once", "run"], password_for: [],
}) as never;

afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("a card's deadline", () => {
  it("is said in hours, then minutes", () => {
    expect([expiresWords(23 * 3600_000), expiresWords(12 * 60_000 - 1), expiresWords(30_000)]).toEqual(
      ["expires in 23 h", "expires in 12 min", "expires in under a minute"]);
  });

  it("is said on the card, and when it passes the card is withdrawn with nothing left to tap", () => {
    vi.useFakeTimers();
    render(<ApprovalCard row={row(Date.now() + 12 * 60_000)} />);
    expect(screen.getByTestId("approval-expires").textContent).toBe("expires in 12 min");
    act(() => { vi.advanceTimersByTime(12 * 60_000 + 100); });
    expect(screen.getByTestId("approval-expired").textContent).toMatch(/^Expired, nothing ran · /);
    expect(screen.queryByTestId("approval-verbs")).toBeNull();
  });
});
