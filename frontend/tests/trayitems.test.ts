/* The rows and the counts the pill and the panel share. */
import { describe, expect, it } from "vitest";

import { doneRows, openRows, tallies, type Occurrence, type Tree } from "../src/kernel/lib/trayitems";

const tree = (parent: string | null, subs: Tree["subagents"] = []): Tree => ({
  root: { trace_id: "x", parent_trace_id: parent, title: parent ? "reader" : null, status: "running",
          started: null, pending_card: null },
  subagents: subs,
});

describe("openRows", () => {
  it("groups by the read a run came from and takes the title from the prompt's first line", () => {
    const rows = openRows([{ trace_id: "a", raw_prompt: "\n  railway\nmore" }],
                          [{ trace_id: "b", task: "draft" }], new Map(), []);
    expect(rows.map((r) => [r.id, r.group, r.title])).toEqual([
      ["turn:a", "needs", "railway"], ["turn:b", "working", "draft"]]);
  });

  it("draws a run whose tree has a parent as a child task, once", () => {
    const sub = { trace_id: "c", parent_trace_id: "a", title: "reader", status: "running",
                  started: null, pending_card: null };
    const rows = openRows([], [{ trace_id: "a" }, { trace_id: "c" }],
                          new Map([["a", tree(null, [sub])], ["c", tree("a")]]), []);
    expect(rows.filter((r) => r.kind === "child").map((r) => r.id)).toEqual(["child:c"]);
  });

  it("carries whether a child read outside text, and only for a child", () => {
    const read = { trace_id: "c", parent_trace_id: "a", title: "reader", status: "running",
                   started: null, pending_card: null, outside: true };
    const rows = openRows([], [{ trace_id: "a" }], new Map([["a", tree(null, [read])]]), []);
    expect(rows.find((r) => r.id === "child:c")?.outside).toBe(true);
    expect(rows.find((r) => r.id === "turn:a")?.outside).toBeUndefined();
  });

  it("holds a child that is parked on a card, and drops one that failed", () => {
    const parked = { trace_id: "p", parent_trace_id: "a", title: "p", status: "needs_approval",
                     started: null, pending_card: null };
    const failed = { ...parked, trace_id: "f", status: "error" };
    const rows = openRows([], [{ trace_id: "a" }], new Map([["a", tree(null, [parked, failed])]]), []);
    expect(rows.find((r) => r.id === "child:p")?.group).toBe("needs");
    expect(rows.find((r) => r.id === "child:f")).toBeUndefined();
  });

  it("takes jobs from the schedule's history and leaves a job's own run out of the turns", () => {
    const history: Occurrence[] = [
      { id: 1, job: "mail sync", status: "running", trace_id: "j" },
      { id: 2, job: "old", status: "ok", trace_id: "k" }];
    const rows = openRows([], [{ trace_id: "j" }, { trace_id: "q", job: "x" }], new Map(), history);
    expect(rows.map((r) => r.id)).toEqual(["job:1"]);
  });

  it("closes a held turn whose approval left the queue, and keeps a held plan and a live card", () => {
    const expired = { trace_id: "old", status: "needs_approval", raw_prompt: "Delete everything" };
    const live = { trace_id: "new", status: "needs_approval", raw_prompt: "Send it" };
    const plan = { trace_id: "p", status: "needs_spec", raw_prompt: "A plan" };
    const rows = openRows([expired, live, plan], [], new Map(), [], new Set(["new"]));
    expect(rows.map((r) => r.id)).toEqual(["turn:new", "turn:p"]);
  });
});

describe("tallies and doneRows", () => {
  it("count each group once, whatever draws them", () => {
    const rows = openRows([{ trace_id: "a" }], [{ trace_id: "b" }, { trace_id: "c" }], new Map(), []);
    expect(tallies(rows)).toEqual({ running: 2, held: 1, items: 3 });
  });

  it("keeps what finished ok, by the read that says so", () => {
    const gone = openRows([], [{ trace_id: "a" }, { trace_id: "b" }], new Map(),
                          [{ id: 5, job: "j", status: "running" }]);
    const done = doneRows(gone, new Set(["a"]), [{ id: 5, job: "j", status: "ok" }]);
    expect(done.map((r) => [r.id, r.group])).toEqual([["turn:a", "done"], ["job:5", "done"]]);
    expect(tallies(done)).toEqual({ running: 0, held: 0, items: 2 });
  });
});

describe("a run the owner just started", () => {
  it("is work in the tray while it is queued, before the clock claims it", () => {
    const rows = openRows([], [], new Map(), [{ id: 9, job: "security-review", status: "queued" }]);
    expect(rows.map((r) => [r.id, r.group])).toEqual([["job:9", "working"]]);
  });
});
