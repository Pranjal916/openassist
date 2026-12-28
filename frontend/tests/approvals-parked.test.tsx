/* A card that waited out the night in Approvals (docs/specs/park-resume.md, "What the card says"): the queue marks it parked, the card in front says when it was
 * parked and when it closes, what the run had read (and that it read something when the names were lost, never that it was clean), and a tool turned
 * off since. Its verbs are Allow once and Deny only, the console serves it `scopes: ["once"]` and the card draws what it was told: no "Allow for this
 * task", no "Always allow". A link that names a card (`?card=`, Details on a morning card) puts that card in front. */
import { act, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import Approvals from "../src/surfaces/approvals/Approvals";

const NOON = new Date(2026, 10, 5, 13, 0).getTime();
const HOUR = 3_600_000;
const NONE = { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] };
let next = 200;

function row(over: Record<string, unknown> = {}) {
  const id = next++;
  return {
    id, trace_id: `t-${id}`, span_id: `call-${id}`, ns: "work", tool: "mcp__github__create_issue", rule: "irreversible-needs-approval", reason: "create_issue files an issue",
    requested_at: NOON - id * 1000, input_digest: "create_issue: title x", preview: { kind: "tool_call", tool: "mcp__github__create_issue", action: "create_issue: title x" },
    risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
    kind: "plugin_tool", plugin: "github", session_id: null, scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null, ...over,
  };
}
const parkedRow = (task: string, over: Record<string, unknown> = {}, info: Record<string, unknown> = {}) => row({
  scopes: ["once"], trace_id: `task-leg:${task}-1`,
  parked: { id: `park-${next}`, task, plugin: "github", tool: "create_issue", parked_ms: NOON - 5 * HOUR, expires_ms: NOON + 66 * HOUR, sources: [], read_something: false, runnable: true, ...info },
  ...over,
});

function serve(pending: ReturnType<typeof row>[], cards: Record<string, unknown>[] = []) {
  mocks.api.mockImplementation((path: string) => {
    const url = new URL(path, "http://x");
    if (url.pathname === "/approvals") return Promise.resolve(url.searchParams.get("state") === "history" ? { items: [], total: 0, limit: 25, cursor: null } : pending);
    if (url.pathname === "/parked") return Promise.resolve({ version: 1, readable: true, says: "", waiting: cards.length, cards, recent: [], refused: NONE });
    if (url.pathname === "/plugins") return Promise.resolve([{ name: "github", title: "GitHub" }]);
    return Promise.resolve({});
  });
}
async function open(at = "/approvals") {
  render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/approvals" element={<Approvals />} /></Routes></MemoryRouter>);
  await act(async () => {});
}
const verbs = () => within(screen.getByTestId("approval-verbs")).getAllByRole("button").map((b) => b.textContent!.replace(/\s+/g, " ").trim());

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); setSingleKeys(false); });
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

describe("a morning card in Approvals", () => {
  it("is marked parked in the list, and the card says when it was parked, when it closes, and what the run had read", async () => {
    const parked = parkedRow("nightly_backup_check", {}, { sources: ["web_fetch https://status.example.org/", "mcp__proxmox__get_vm_status"] });
    serve([parked, row({ session_id: "s-chat" })]);
    await open();
    const items = screen.getAllByTestId("queue-item");
    const mine = items.find((li) => li.getAttribute("data-approval") === String(parked.id))!;
    expect(within(mine).getByTestId("queue-parked").textContent).toBe("parked");
    expect(mine.textContent).toContain("Task · Nightly backup check");
    expect(items.filter((li) => within(li).queryByTestId("queue-parked"))).toHaveLength(1);
    const note = screen.getByTestId("approval-parked");
    expect(note.textContent).toContain("Parked");
    expect(note.textContent).toContain("Task · Nightly backup check · 5h ago · closes in 2d");
    expect(screen.getByTestId("approval-parked-read").textContent).toBe("The run had read: web_fetch https://status.example.org/, mcp__proxmox__get_vm_status");
  });

  it("offers Allow once and Deny and nothing else: no Allow for this task, no Always allow, even if the row's scopes said so", async () => {
    serve([parkedRow("nightly_backup_check", { scopes: ["once", "run", "mark", "always"] })]);
    await open();
    expect(verbs()).toEqual(["Allow once", "Don't allow"]);
    const text = screen.getByTestId("approval-card").textContent!;
    for (const never of ["for this task", "Always allow", "Edit"]) expect(text).not.toContain(never);
    expect(screen.getByTestId("approval-parked").textContent).toContain("One step, once: a morning card gives no standing yes.");
  });

  it("says a run read something when the names were lost, and says nothing of a clean run when no source is named", async () => {
    serve([parkedRow("a_task", {}, { read_something: true })]);
    await open();
    expect(screen.getByTestId("approval-parked-read").textContent).toContain("read something earlier in the night; the name of it was not kept");
    document.body.innerHTML = "";
    serve([parkedRow("b_task")]);
    await open();
    expect(screen.queryByTestId("approval-parked-read")).toBeNull();
    expect(screen.getByTestId("approval-parked").textContent).not.toMatch(/clean|read nothing/i);
  });

  it("says a tool turned off since the night, and what the agent said the last time the step did not run, from the sentinel's own list", async () => {
    const parked = parkedRow("c_task");
    serve([parked], [{ id: parked.parked.id, approval_id: parked.id, task: "c_task", run_trace: parked.trace_id, plugin: "github", tool: "create_issue", off_now: true,
      report: "Did not run: The sentinel did not run this [approval-unverified]" }]);
    await open();
    expect(await screen.findByTestId("approval-parked-off")).toBeTruthy();
    expect(screen.getByTestId("approval-parked-report").textContent).toContain("Did not run: The sentinel did not run this");
  });

  it("puts the card a link names in front of the others", async () => {
    const older = parkedRow("d_task");
    const newer = row({ session_id: "s-chat", requested_at: NOON });
    serve([newer, older]);
    await open(`/approvals?card=${older.id}`);
    expect(screen.getByTestId("queue-detail").getAttribute("data-approval")).toBe(String(older.id));
  });

  it("is plain for a card that did not wait out the night: no mark, no note, and its own verbs", async () => {
    serve([row({ session_id: "s-chat" })]);
    await open();
    expect(screen.queryByTestId("queue-parked")).toBeNull();
    expect(screen.queryByTestId("approval-parked")).toBeNull();
    expect(verbs().join("|")).toContain("Allow for this task");
  });
});
