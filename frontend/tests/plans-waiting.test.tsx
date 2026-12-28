/* A plan held for the owner's yes files no card, so it was in no list of what waits on the owner. The Approvals page lists it (`GET /waiting/plans`), with Reject from the row, so a plan
 * whose card can no longer be drawn is still answered; the shell's one number counts it. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "0" }));

import type { HeldPlan } from "../src/contract/wire";
import Approvals from "../src/surfaces/approvals/Approvals";
import { PLANS } from "../src/surfaces/approvals/words";

const PLAN: HeldPlan = { kind: "plan", trace_id: "t-plan", session_id: "s-1", title: "Backup retention fix", since_ms: 1_700_000_000_000, card: true };
const GONE: HeldPlan = { ...PLAN, trace_id: "t-gone", session_id: null, title: "Old plan", card: false };

let plans: HeldPlan[] = [];
const page = () => render(<MemoryRouter initialEntries={["/approvals"]}><Routes><Route path="/approvals" element={<Approvals />} /></Routes></MemoryRouter>);

beforeEach(() => {
  plans = [PLAN, GONE];
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/waiting/plans") return Promise.resolve(plans);
    if (path.startsWith("/runs/") && init?.method === "POST") { plans = plans.filter((p) => !path.includes(p.trace_id)); return Promise.resolve({}); }
    if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 25, cursor: null });
    return Promise.resolve([]);
  });
});

describe("Plans waiting for you", () => {
  it("lists each plan by its conversation's name, says one that cannot be drawn cannot be accepted, and links to where it is answered", async () => {
    page();
    const rows = await screen.findAllByTestId("plan-row");
    expect(rows.map((r) => r.getAttribute("data-run"))).toEqual(["t-plan", "t-gone"]);
    expect(within(rows[0]!).getByText("Backup retention fix")).toBeTruthy();
    expect(within(rows[0]!).getByText(PLANS.line)).toBeTruthy();
    expect(within(rows[0]!).getByRole("link", { name: PLANS.open }).getAttribute("href")).toBe("/chat/s-1");
    expect(within(rows[1]!).getByText(PLANS.gone)).toBeTruthy();
    expect(within(rows[1]!).getByRole("link", { name: PLANS.openGone }).getAttribute("href")).toBe("/chat/run/t-gone");
  });

  it("rejects from the row with the plan's own reason and the row goes", async () => {
    page();
    const row = (await screen.findAllByTestId("plan-row"))[1]!;
    fireEvent.click(within(row).getByRole("button", { name: PLANS.reject }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/runs/t-gone/cancel", { method: "POST", body: { reason: "plan-rejected" } }));
    await waitFor(() => expect(screen.getAllByTestId("plan-row")).toHaveLength(1));
  });

  it("says why when the reject was not taken and keeps the row", async () => {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/waiting/plans") return Promise.resolve(plans);
      if (init?.method === "POST") return Promise.reject(new Error("no such run"));
      return Promise.resolve(path.startsWith("/approvals?state=history") ? { items: [], total: 0, limit: 25, cursor: null } : []);
    });
    page();
    fireEvent.click(within((await screen.findAllByTestId("plan-row"))[0]!).getByRole("button", { name: PLANS.reject }));
    expect((await screen.findByRole("alert")).textContent).toContain(PLANS.notRejected("no such run"));
    expect(screen.getAllByTestId("plan-row")).toHaveLength(2);
  });

  it("draws nothing when no plan waits", async () => {
    plans = [];
    page();
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/waiting/plans"));
    expect(screen.queryByTestId("plan-row")).toBeNull();
  });
});
