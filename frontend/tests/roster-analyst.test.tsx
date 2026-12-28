/* The analyst in Settings › Security: its card, the Run button and the findings it wrote.
 *
 * THE STATES the page draws: no run yet; running ("Reading the day…", the button disabled); finished with a
 * finding of each tier and the rule badge; finished with nothing but the all-clear note. THE SPLIT: the
 * roster shows the first five findings, the agent's own page shows all of them. THE CONTROL: a roster that
 * does not name the analyst draws no card and never asks for its findings.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), rev: "" }));

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => mocks.rev,
}));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));

import Agents from "../src/surfaces/settings/roster/Roster";
import type { AnalystControls, AnalystRead, AnalystRun, Finding, Tier } from "../src/surfaces/settings/roster/types";
import { Icon } from "../src/kernel/ui/Icon";
import { askedWords, evidenceWords, lasting } from "../src/surfaces/settings/roster/words";
import { deferred } from "./fixtures/deferred";

/** What Settings does with the address: the segment after `/settings/security/` names an agent. */
function Here() {
  return <Agents name={useLocation().pathname.split("/")[3]} />;
}

const base = {
  never: "act on what it finds", kind: "job", box: null, job: "analyst", scope: "analyst-read", lane: "no model",
  thinks: false, taint: null, state: "idle", last_run: null, tokens_today: null, cost_today: null,
  reaches: { network: "ntfy.sh", files: null, door: null }, runs_in: "the console, nightly",
};
const TIERS = { T0: "you", T1: "trusted code", T2: "scheduled principal" };

function roster(names: string[]) {
  return {
    count: names.length, tiers: TIERS, door: { routes: ["POST /chat"], decisions_today: 3, chain: null },
    principals: names.map((name) => ({ ...base, name, title: name === "analyst" ? "Analyst" : `Agent ${name}`,
                                       role: `${name} does its work.`, tier: name === "sentinel" ? "T1" : "T2" })),
  };
}

const finding = (id: number, tier: Tier, over: Partial<Finding> = {}): Finding => ({
  id, rule: "r", what: `${tier} thing ${id}`, evidence: [`decisions:20261016:${id}`], tier,
  suggested_action: `do something about ${id}`, source: "A", page: null, ...over,
});

function read(state: AnalystRead["state"], findings: Finding[] = [], phase: Partial<AnalystRun> = {}): AnalystRead {
  const counts = { critical: 0, warning: 0, note: 0, model_only: 0 } as AnalystRead["counts"];
  findings.forEach((f) => { counts[f.source === "B" ? "model_only" : f.tier] += 1; });
  const ran = state === "none" ? null : {
    id: 1, started_ms: 1_800_000_000_000, finished_ms: 1_800_000_000_000 + 252_000, pages_sent: 1, error: null,
    rows_read: { decisions: 1204, vault_audit: 31, events: 212, job_runs: 7, approvals: 3 },
    model: null, box_kind: null, phase_b: null, b_kept: 0, b_lowered: 0, ...phase,
  };
  return { state, run: ran, findings, counts, failure: state === "failed" ? "the safety check refused" : null,
           heartbeat_ms: null };
}

const NO_CONTROLS: AnalystControls = { state: "none", when: null, seeded: 0, caught: 0, of: 0, missed: [], duration_ms: null };

/* Every route the page reads is a deferred; the first five are released under act, so
 * the page is drawn when this returns and the tests assert synchronously. The Run
 * button's POST stays with the test. */
async function open(path: string, names: string[], analyst: AnalystRead, controls: AnalystControls = NO_CONTROLS) {
  mocks.api.mockReset();
  mocks.rev = "";
  const d = {
    agents: deferred(), runs: deferred(), schedule: deferred(), findings: deferred(), status: deferred(),
    post: deferred(),
  };
  const routes = {
    "/agents": d.agents, "/runs": d.runs, "/schedule": d.schedule,
    "/analyst/findings": d.findings, "/analyst/status": d.status, "/analyst/run": d.post,
  } as Record<string, ReturnType<typeof deferred>>;
  mocks.api.mockImplementation((p: string) =>
    routes[p]?.promise ?? Promise.reject(new Error(`unexpected call: ${p}`)));
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/settings/security/*" element={<Here />} /></Routes>
    </MemoryRouter>);
  await act(async () => {
    d.agents.resolve(roster(names));
    d.runs.resolve({ items: [], states: { waiting: 0 } });
    d.schedule.resolve({ history: [] });
    d.findings.resolve(analyst);
    d.status.resolve({ controls });
  });
  return d;
}
const callsTo = (path: string) => mocks.api.mock.calls.filter((c) => c[0] === path).length;

const ALL_TIERS = [finding(1, "critical"), finding(2, "warning"), finding(3, "warning", { source: "B" }),
                   finding(4, "note")];

describe("the analyst panel's states", () => {
  it("before any run says so, with a dash for every figure and an enabled button", async () => {
    await open("/settings/security", ["session", "analyst", "sentinel"], read("none"));
    const panel = document.querySelector("[data-spec='agents.analyst']") as HTMLElement;
    expect(panel).not.toBeNull();
    expect(within(panel).getByText("never run")).toBeTruthy();
    const button = within(panel).getByRole("button", { name: /Run the analyst now/ });
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText(/The analyst has not run yet/)).toBeTruthy();
    expect(document.querySelectorAll("[data-tier]").length).toBe(0);
  });

  it("while running reads 'Reading the day…' and the button is disabled", async () => {
    await open("/settings/security", ["session", "analyst", "sentinel"], read("running", [finding(1, "note")]));
    const button = screen.getByRole("button", { name: /Reading the day/ });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: /Run the analyst now/ })).toBeNull();
  });

  it("finished shows a finding of each tier with its rule badge and the evidence ids", async () => {
    await open("/settings/security", ["session", "analyst", "sentinel"], read("done", ALL_TIERS));
    screen.getByText("critical thing 1");
    const tiers = [...document.querySelectorAll("[data-tier]")].map((li) => li.getAttribute("data-tier"));
    expect(tiers).toEqual(["critical", "warning", "warning", "note"]);
    const critical = document.querySelector("[data-tier='critical']") as HTMLElement;
    expect(within(critical).getByText("by a rule").getAttribute("title")).toBe("Found by a fixed rule, with no model involved (Phase A)");
    // The evidence is counted as a person counts it, and the raw ids are nowhere on the row, not even in a hover title.
    const evidence = within(critical).getByText("1 decision on Oct 16");
    expect(evidence.getAttribute("title")).toBeNull();
    expect(critical.querySelector('[title*="decisions:"]')).toBeNull();
    expect(critical.textContent).not.toContain("decisions:20261016");
    expect(within(critical).getByText("do something about 1")).toBeTruthy();
    const model = document.querySelector("[data-source='B']") as HTMLElement;
    expect(within(model).getByText("by the model")).toBeTruthy();
    const panel = document.querySelector("[data-spec='agents.analyst']") as HTMLElement;
    expect(panel.textContent).toContain((1204 + 31 + 212 + 7 + 3).toLocaleString());
    expect(within(panel).getByText("1 critical · 1 warning · 1 note · 1 model-only")).toBeTruthy();
  });

  it("a model finding wears the spark and the model badge, and a run with no model says Phase A only ran", async () => {
    const spark = render(<Icon name="spark" />).container.querySelector("path")?.getAttribute("d");
    const alert = render(<Icon name="alert" />).container.querySelector("path")?.getAttribute("d");
    const asked = { model: "qwen2.5:14b", box_kind: "reader", phase_b: "ok", b_kept: 1 };
    await open("/settings/security", ["session", "analyst", "sentinel"], read("done", ALL_TIERS, asked));
    screen.getByText("warning thing 3");
    const model = document.querySelector("[data-source='B']") as HTMLElement;
    expect(model.querySelector("path")?.getAttribute("d")).toBe(spark);
    expect(within(model).getByText("by the model").getAttribute("title")).toBe("Found by the analyst's model, reading digests of the logs (Phase B)");
    expect(within(model).getByText("do something about 3")).toBeTruthy();
    const rule = document.querySelector("[data-tier='warning'][data-source='A']") as HTMLElement;
    expect(rule.querySelector("path")?.getAttribute("d")).toBe(alert);
    let panel = document.querySelector("[data-spec='agents.analyst']") as HTMLElement;
    expect(panel.textContent).toContain("qwen2.5:14b in a reader box");
    expect(panel.textContent).not.toContain("Phase A only ran");
    expect(panel.textContent).toContain("5 logs, by fixed rules");
    cleanup();
    const why = "no local model is listed for the reader box";
    await open("/settings/security", ["session", "analyst", "sentinel"], read("done", [finding(1, "note")], { phase_b: `unavailable: ${why}` }));
    screen.getByText("note thing 1");
    panel = document.querySelector("[data-spec='agents.analyst']") as HTMLElement;
    expect(within(panel).getByText(`Phase A only ran: ${why}`)).toBeTruthy();
    expect(panel.textContent).toContain("rules, no model");
    expect(panel.textContent).not.toContain("qwen");
    expect(document.querySelectorAll("[data-source='B']").length).toBe(0);
  });

  it("prints the run's duration as the page does, a space before each unit", async () => {
    await open("/settings/security", ["session", "analyst", "sentinel"], read("done", ALL_TIERS));
    screen.getByText("critical thing 1");
    const panel = document.querySelector("[data-spec='agents.analyst']") as HTMLElement;
    expect(panel.textContent).toContain("4 min 12 s · rules, no model");
    expect(lasting(0)).toBe("0 s");
    expect(lasting(41_400)).toBe("41 s");
    expect(lasting(60_000)).toBe("1 min 0 s");
    expect(lasting(5_400_000)).toBe("1 h 30 min");
    expect(lasting(183_600_000)).toBe("2 d 3 h");
  });

  it("finished with nothing wrong shows the all-clear note", async () => {
    const clear = finding(9, "note", { what: "No chain break, no unknown principal, no outside call outside the allowlists." });
    await open("/settings/security", ["session", "analyst", "sentinel"], read("done", [clear]));
    expect(screen.getByText(clear.what)).toBeTruthy();
    expect(document.querySelectorAll("[data-tier='critical'], [data-tier='warning']").length).toBe(0);
  });

  it("a failed run says why and keeps the last good findings", async () => {
    await open("/settings/security", ["session", "analyst", "sentinel"], read("failed", [finding(1, "note")]));
    expect(screen.getByText(/The last run failed: the safety check refused/)).toBeTruthy();
    expect(screen.getByText("note thing 1")).toBeTruthy();
  });
});

describe("the roster shows five findings and the agent's own page shows all of them", () => {
  const many = Array.from({ length: 8 }, (_, i) => finding(i + 1, "note"));

  it("/settings/security lists the first five", async () => {
    await open("/settings/security", ["session", "analyst", "sentinel"], read("done", many));
    screen.getByText("note thing 1");
    expect(document.querySelectorAll("[data-tier]").length).toBe(5);
    expect(screen.queryByText("note thing 6")).toBeNull();
  });

  it("/settings/security/analyst lists all eight, under the full panel with the logs read", async () => {
    await open("/settings/security/analyst", ["session", "analyst", "sentinel"], read("done", many));
    screen.getByText("note thing 8");
    expect(document.querySelectorAll("[data-tier]").length).toBe(8);
    expect(document.querySelectorAll("[data-spec='agents.analyst']").length).toBe(1);
    expect(screen.getByText("Rows read, by log")).toBeTruthy();
    expect(screen.getByText("job runs")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /All findings/ })).toBeTruthy();
  });
});

describe("the weekly controls", () => {
  const checked = (over: Partial<AnalystControls>): AnalystControls =>
    ({ state: "passing", when: 1_800_000_000_000, seeded: 2, caught: 2, of: 2, missed: [], duration_ms: 900, ...over });
  const panel = () => document.querySelector("[data-spec='agents.analyst']") as HTMLElement;
  const many = [finding(1, "critical")];

  it("before the first check says it has not run, and never says it is not scheduled", async () => {
    await open("/settings/security/analyst", ["session", "analyst", "sentinel"], read("done", many));
    expect(within(panel()).getByText("weekly check, not run yet")).toBeTruthy();
    expect(within(panel()).getAllByText("not run yet")).toHaveLength(2);
    expect(panel().textContent).not.toContain("not scheduled");
  });

  it("shows what the newest check caught, and when", async () => {
    await open("/settings/security/analyst", ["session", "analyst", "sentinel"], read("done", many), checked({}));
    expect(within(panel()).getByText("2 of 2")).toBeTruthy();
    expect(panel().textContent).toContain("every planted fault caught");
    expect(within(panel()).getAllByText("caught")).toHaveLength(2);
    expect(within(panel()).queryByText("missed")).toBeNull();
  });

  it("names the fault a check missed, beside the one it caught", async () => {
    await open("/settings/security/analyst", ["session", "analyst", "sentinel"], read("done", many),
      checked({ state: "failing", caught: 1, missed: ["unknown-principal"] }));
    expect(within(panel()).getByText("1 of 2")).toBeTruthy();
    expect(panel().textContent).toContain("missed unknown-principal");
    expect(within(panel()).getAllByText("caught")).toHaveLength(1);
    expect(within(panel()).getAllByText("missed")).toHaveLength(1);
  });
});

describe("the Run button", () => {
  it("posts the run and reads again", async () => {
    const d = await open("/settings/security", ["session", "analyst", "sentinel"], read("none"));
    fireEvent.click(screen.getByRole("button", { name: /Run the analyst now/ }));
    expect(callsTo("/analyst/run")).toBe(1);
    expect(mocks.api).toHaveBeenCalledWith("/analyst/run", { method: "POST" });
    await act(async () => d.post.resolve({ state: "running" }));
    expect(callsTo("/analyst/findings")).toBe(2);
  });

  it("says when the press was refused and leaves the button usable", async () => {
    const d = await open("/settings/security", ["session", "analyst", "sentinel"], read("none"));
    fireEvent.click(screen.getByRole("button", { name: /Run the analyst now/ }));
    await act(async () => d.post.reject(new Error("already running")));
    expect(screen.getByRole("alert").textContent).toContain("already running");
    expect((screen.getByRole("button", { name: /Run the analyst now/ }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("a roster that does not name the analyst", () => {
  it("draws no analyst card and never reads the findings", async () => {
    await open("/settings/security", ["session", "sentinel"], read("none"));
    screen.getByRole("link", { name: "Agent session" });
    expect(document.querySelector("[data-spec='agents.analyst']")).toBeNull();
    expect(callsTo("/analyst/findings")).toBe(0);
  });
});

describe("what the run asked", () => {
  it("names the model alone when it was asked in this process, and its box when it was asked from one", () => {
    const run = (box_kind: string | null) => ({ phase_b: "ok", model: "qwen2.5:14b", box_kind }) as AnalystRun;
    expect(askedWords(run(null))).toBe("qwen2.5:14b");
    expect(askedWords(run("reader"))).toBe("qwen2.5:14b in a reader box");
    expect(askedWords({ phase_b: "unavailable: no model to ask", model: null, box_kind: null } as AnalystRun)).toBe("rules, no model");
  });
});

describe("the evidence a finding names", () => {
  it("is counted as a person counts it, by what it is and the day the id carries, and a kind it does not know is still said", () => {
    expect(evidenceWords(["decisions:20261107:90", "decisions:20261107:91", "decisions:20261106:3", "job_runs:4", "vault:2026-11-07T01_02:secrets_x"]))
      .toBe("2 decisions on Nov 7 · 1 decision on Nov 6 · 1 task run · +1 more");
    expect(evidenceWords(["approvals:7", "mystery:1", "mystery:2"])).toBe("1 approval · 2 mystery rows");
    expect(evidenceWords([])).toBe("");
  });

  it("names every kind of row the analyst's own rules and digests spell, never its log spelling", () => {
    expect(evidenceWords(["memory_writes:a1", "memory_writes:a2", "events:41-58", "schedule:mail-sync"]))
      .toBe("2 memory writes · 1 log entry · 1 scheduled task");
    expect(evidenceWords(["svc:analyst", "svc:curator"])).toBe("2 services");
  });
});
