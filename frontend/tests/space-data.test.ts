/* What a block reads from a watch rule's last result (`kernel/ui/spaceData.ts`): the rows of a structured result and of one in words, the column
 * a row lacks, a block none of whose columns the result has, and which values are a meter or a line. Synthetic results throughout. */
import { afterEach, describe, expect, it } from "vitest";

import type { SpaceBlockDef } from "../src/contract/wire";
import { when } from "../src/kernel/lib/format";
import { cellText, has, label, markdownish, percent, readAgo, reading, rowsOf, seriesOf, timeOf, unitOf } from "../src/kernel/ui/spaceData";

const block = (kind: SpaceBlockDef["kind"], columns: string[]): SpaceBlockDef => ({ id: "b", kind, from: "r", columns, today: false });

describe("the rows of a result", () => {
  it("are the list of objects the block's columns are in, else the result itself", () => {
    expect(rowsOf({ total: 2, nodes: [{ node: "node1" }, { node: "node2" }] }, ["node"])).toEqual([{ node: "node1" }, { node: "node2" }]);
    expect(rowsOf({ cpu: 12, mem: 40 }, ["cpu"])).toEqual([{ cpu: 12, mem: 40 }]);
    expect(rowsOf({ ids: [1, 2, 3] }, ["id"])).toEqual([{ ids: [1, 2, 3] }]);
  });

  it("is not the first list: the store keeps keys sorted, so an empty `errors` beside `nodes` must not win", () => {
    // `errors` sorts before `nodes`, which is the order `GET /blocks` gives them back in.
    const result = { errors: [], nodes: [{ node: "nas", status: "down" }] };
    expect(Object.keys(result)[0]).toBe("errors");
    expect(rowsOf(result, ["node", "status"])).toEqual([{ node: "nas", status: "down" }]);
    expect(rowsOf({ checks: [], failures: [{ id: "backup" }] }, ["id"])).toEqual([{ id: "backup" }]);
    expect(reading(block("table", ["node", "status"]), result).none).toBeNull();
  });

  it("is not the first list either when another list lacks the columns", () => {
    const result = { disks: [{ dev: "sda" }], nodes: [{ node: "a" }] };
    expect(rowsOf(result, ["node"])).toEqual([{ node: "a" }]);
    expect(reading(block("table", ["node"]), result).none).toBeNull();
  });

  it("is the result itself when it holds a column and an empty list beside it, the first list with a row when none has a column, and none only when every list is empty", () => {
    expect(rowsOf({ errors: [], node: "a", status: "up" }, ["node", "status"])).toEqual([{ errors: [], node: "a", status: "up" }]);
    expect(rowsOf({ a: [{ x: 1 }], b: [{ y: 2 }] }, ["node"])).toEqual([{ x: 1 }]);
    expect(rowsOf({ errors: [], nodes: [] }, ["node"])).toEqual([]);
    expect(reading(block("table", ["node"]), { errors: [], nodes: [] }).none).toBe("Nothing came back from the tool.");
  });

  it("are a line each for a tool that answered in words, with the empty lines gone", () => {
    expect(rowsOf({ text: "[DIR] a\n\n[FILE] b.txt\n" })).toEqual([{ text: "[DIR] a" }, { text: "[FILE] b.txt" }]);
    expect(rowsOf({ text: "" })).toEqual([]);
  });

  it("holds a column only as its own key, never one the prototype has", () => {
    expect(has({ node: "a" }, "node")).toBe(true);
    expect(has({ node: "a" }, "constructor")).toBe(false);
    expect(has({ node: "a" }, "toString")).toBe(false);
    expect(reading(block("table", ["constructor"]), { node: "a" }).none).toBe("The tool's answer has no constructor. It has node: a.");
  });
});

describe("a block that draws part of an answer says what it left out", () => {
  const nodes = block("table", ["node", "status"]);

  it("names the list it did not draw when two lists hold the columns: `active` sorts first, so `failed` is left out and said", () => {
    const result = { active: [{ node: "a", status: "ok" }], failed: [{ node: "nas", status: "down" }] };
    const { rows, none, left } = reading(nodes, result);
    expect([rows, none]).toEqual([[{ node: "a", status: "ok" }], null]);
    expect(left).toBe("The tool's answer also has failed (1), not drawn here.");
  });

  it("names the list when it holds none of the columns, so an `errors` list beside the nodes is not passed over in silence", () => {
    const result = { errors: [{ message: "node2 unreachable" }, { message: "node3 unreachable" }], nodes: [{ node: "a", status: "ok" }] };
    const { rows, left } = reading(nodes, result);
    expect(rows).toEqual([{ node: "a", status: "ok" }]);
    expect(left).toBe("The tool's answer also has errors (2), not drawn here.");
  });

  it("names the nodes it did not draw when an `errors` list shares a column and wins, rather than letting every healthy node vanish unsaid", () => {
    const result = { errors: [{ node: "node2", message: "unreachable" }], nodes: [{ node: "a", status: "ok" }, { node: "b", status: "ok" }] };
    const { rows, left } = reading(nodes, result);
    expect(rows).toEqual([{ node: "node2", message: "unreachable" }]);
    expect(left).toBe("The tool's answer also has nodes (2), not drawn here.");
  });

  it("says an error beside an empty list is the answer, with its text, and not that nothing came back", () => {
    const { rows, none, left } = reading(nodes, { error: "auth expired", nodes: [] });
    expect([rows, left]).toEqual([[], null]);
    expect(none).toBe("The tool's answer has no node and status. It has error: auth expired and nodes (0).");
    expect(none).not.toContain("Nothing came back");
  });

  it("says an empty list is empty and not a failure, with a count beside it said only when it is not 0, while an error or a flag beside an empty list stays the answer", () => {
    const ledger = block("list", ["date", "name", "category", "amount"]);
    expect(reading(ledger, { total: 0, transactions: [] }).none).toBe("No transactions.");
    expect(reading(ledger, { total: 57, transactions: [] }).none).toBe("No transactions here (total: 57).");
    expect(reading(ledger, { page: 2, total: 57, transactions: [] }).none).toBe("No transactions here (page: 2 and total: 57).");
    expect(reading(ledger, { tags: [], total: 0, transactions: [] }).none).toBe("No tags and transactions.");
    expect(reading(ledger, { transactions: [] }).none).toBe("Nothing came back from the tool.");
    expect(reading(ledger, { error: "auth expired", transactions: [] }).none).toBe("The tool's answer has no date, name, category and amount. It has error: auth expired and transactions (0).");
    expect(reading(ledger, { partial: true, total: 0, transactions: [] }).none).toContain("It has partial: true");
  });

  it("says nothing came back only when the result holds nothing else, and names no list of an answer that drew its own", () => {
    expect(reading(nodes, { errors: [], nodes: [] }).none).toBe("Nothing came back from the tool.");
    expect(reading(nodes, { error: "", nodes: [], note: null }).none).toBe("Nothing came back from the tool.");
    expect(reading(nodes, { nodes: [{ node: "a" }], errors: [] }).left).toBeNull();
    expect(reading(nodes, { nodes: [{ node: "a" }] }).left).toBeNull();
  });
});

/* THE INVARIANT, as a table over the shapes a result takes: every top-level key that holds something is DRAWN or NAMED, and a key that is drawn is not
 * named. `drawn` is what the shape's author says the block draws; the test works out the rest from the sentence the block says. The shapes are the
 * ones the reviews found, one by one, and the table is where the next one goes. */
const A = { node: "a", status: "ok" };
const SHAPES: { shape: string; block: SpaceBlockDef; result: Record<string, unknown>; drawn: string[] }[] = [
  { shape: "a list beside the one drawn", block: block("table", ["node", "status"]), result: { active: [A], failed: [{ node: "nas", status: "down" }] }, drawn: ["active"] },
  { shape: "a list of objects holding no column", block: block("table", ["node", "status"]), result: { errors: [{ message: "node2 unreachable" }], nodes: [A] }, drawn: ["nodes"] },
  { shape: "a list sharing a column that wins", block: block("table", ["node", "status"]), result: { errors: [{ node: "node2", message: "x" }], nodes: [A, A] }, drawn: ["errors"] },
  { shape: "an object beside drawn rows", block: block("table", ["node", "status"]), result: { failure: { node: "nas", reason: "down" }, nodes: [A] }, drawn: ["nodes"] },
  { shape: "a string beside drawn rows", block: block("table", ["node", "status"]), result: { error: "partial: node2 unreachable", nodes: [A] }, drawn: ["nodes"] },
  { shape: "a list of strings beside drawn rows", block: block("table", ["node", "status"]), result: { errors: ["node2 unreachable"], nodes: [A] }, drawn: ["nodes"] },
  { shape: "a mixed list beside drawn rows", block: block("table", ["node", "status"]), result: { errors: [{ m: "x" }, "y"], nodes: [A] }, drawn: ["nodes"] },
  { shape: "a nested failure beside drawn rows", block: block("table", ["node", "status"]), result: { nodes: [A], result: { errors: [{ m: "x" }] } }, drawn: ["nodes"] },
  { shape: "a flag beside drawn rows", block: block("table", ["node", "status"]), result: { nodes: [A], partial: true }, drawn: ["nodes"] },
  { shape: "a flag that says the tool did not succeed, beside drawn rows", block: block("table", ["node", "status"]), result: { items: [A], ok: false }, drawn: ["items"] },
  { shape: "a flag that says the tool did not succeed, beside an empty list", block: block("table", ["node", "status"]), result: { alerts: [], success: false }, drawn: [] },
  { shape: "a zero that is the bad news", block: block("table", ["node", "status"]), result: { hosts: [A], online: 0 }, drawn: ["hosts"] },
  { shape: "a count and a page, which are only quiet", block: block("table", ["node", "status"]), result: { count: 3, nodes: [A], page: 1 }, drawn: ["nodes"] },
  { shape: "the result as the row, with an object beside it", block: block("status", ["node", "status"]), result: { ...A, failure: { m: "x" } }, drawn: ["node", "status"] },
  { shape: "the result as the row, with a list beside it", block: block("list", ["node"]), result: { failed: [A], node: "a" }, drawn: ["failed"] },
  { shape: "stats from the result, with an object beside it", block: block("stats", ["up"]), result: { failure: { m: "x" }, up: "3d" }, drawn: ["up"] },
  { shape: "stats from a list of two rows, of which it draws one", block: block("stats", ["up"]), result: { nodes: [{ up: "1d" }, { up: "2d" }] }, drawn: [] },
  { shape: "stats from a list of one row", block: block("stats", ["up"]), result: { nodes: [{ up: "1d" }], note: "ok" }, drawn: ["nodes"] },
  { shape: "a column that names a list", block: block("table", ["hosts"]), result: { hosts: [{ n: 1 }], total: 3 }, drawn: ["hosts"] },
  { shape: "a result in words with a key beside the words", block: block("list", ["text"]), result: { note: "partial", text: "a\nb" }, drawn: ["text"] },
  { shape: "nothing drawn: an error beside an empty list", block: block("table", ["node", "status"]), result: { error: "auth expired", nodes: [] }, drawn: [] },
  { shape: "nothing drawn: no column anywhere", block: block("table", ["node"]), result: { failure: { m: "x" }, up: true }, drawn: [] },
];

describe("every top-level key of a result is drawn or named", () => {
  for (const { shape, block: b, result, drawn } of SHAPES) {
    it(shape, () => {
      const { none, left } = reading(b, result);
      const text = `${left ?? ""} ${none ?? ""}`;
      const says = (key: string) => text.includes(`${key} (`) || text.includes(`${key}: `);
      const holding = Object.entries(result).filter(([, value]) => !(value === null || value === ""
        || (Array.isArray(value) && !value.length) || (typeof value === "object" && value !== null && !Array.isArray(value) && !Object.keys(value).length))).map(([key]) => key);
      expect(holding.filter((key) => !drawn.includes(key) && !says(key)), `a key neither drawn nor named in: ${text}`).toEqual([]);
      expect(holding.filter((key) => drawn.includes(key) && says(key)), `a key drawn and named too in: ${text}`).toEqual([]);
    });
  }

  it("is quiet only about what holds nothing: null, an empty string, an empty list and an empty object, and never about false or 0", () => {
    const quiet = { errors: [], note: "", extra: null, none: {}, nodes: [A] };
    expect(reading(block("table", ["node", "status"]), quiet).left).toBeNull();
    expect(reading(block("table", ["name", "state"]), { alerts: [], error: null }).none).toBe("Nothing came back from the tool.");
    // `false` and 0 are how a tool says it failed (`ok: false`, `online: 0`), and the page does not guess which are not: a 0 beside an empty list is the list's own count, and a count that is not 0 is said.
    expect(reading(block("table", ["name", "state"]), { alerts: [], total: 0 }).none).toBe("No alerts.");
    expect(reading(block("table", ["name", "state"]), { alerts: [], ok: false }).none).toBe("The tool's answer has no name and state. It has alerts (0) and ok: false.");
    expect(reading(block("table", ["node", "status"]), { errors: 0, nodes: [A], truncated: false }).left)
      .toBe("The tool's answer also has errors: 0 and truncated: false, not drawn here.");
  });

  it("says how many more past the eighth key rather than dropping them, and cuts a long value at 80 characters", () => {
    const keys = Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`k${i + 1}`, `v${i + 1}`]));
    expect(reading(block("table", ["node", "status"]), { nodes: [A], ...keys, long: "x".repeat(200) }).left)
      .toBe("The tool's answer also has k1: v1, k2: v2, k3: v3, k4: v4, k5: v5, k6: v6, k7: v7, k8: v8 and 3 more, not drawn here.");
    expect(reading(block("table", ["node", "status"]), { nodes: [A], long: "x".repeat(200) }).left)
      .toBe(`The tool's answer also has long: ${"x".repeat(79)}…, not drawn here.`);
  });

  it("says a moment the answer holds in the owner's clock, never as the string a tool sent", () => {
    const iso = "2026-11-13T02:06:08Z";
    expect(reading(block("stats", ["net_worth"]), { net_worth: "$1", as_of: iso }).left).toBe(`The tool's answer also has as_of: ${when(Date.parse(iso))}, not drawn here.`);
  });

  it("names the other rows of a stats block, which draws one", () => {
    expect(reading(block("stats", ["up"]), { nodes: [{ up: "1d" }, { up: "2d" }] }).left).toBe("The tool's answer also has nodes (2), not drawn here.");
  });

  it("does not call a column's own list 'not drawn here'", () => {
    expect(reading(block("table", ["hosts"]), { hosts: [{ n: 1 }, { n: 2 }] }).left).toBeNull();
  });
});

describe("a block with nothing to draw says why", () => {
  it("says the tool answered in words when it did, and which column that gives", () => {
    const { none } = reading(block("table", ["node", "status"]), { text: "node1 online" });
    expect(none).toBe("The tool answered in words, so the only column it has is text. This widget reads node and status.");
  });

  it("names the columns the block reads and the keys the result has", () => {
    expect(reading(block("table", ["node", "status", "cpu"]), { name: "node1", up: true }).none)
      .toBe("The tool's answer has no node, status and cpu. It has name: node1 and up: true.");
  });

  it("says an empty answer is empty, and never says it of a block that has a column", () => {
    expect(reading(block("list", ["text"]), { text: "" }).none).toBe("Nothing came back from the tool.");
    expect(reading(block("list", ["text"]), { text: "a" }).none).toBeNull();
    expect(reading(block("table", ["node", "cpu"]), { nodes: [{ node: "node1" }] }).none).toBeNull();
  });

  it("reads a stats block from the result, then from its first row", () => {
    expect(reading(block("stats", ["cpu", "up"]), { nodes: [{ up: "3d" }], cpu: 12 }).rows).toEqual([{ up: "3d", cpu: 12, nodes: [{ up: "3d" }] }]);
    expect(reading(block("stats", ["up"]), { errors: [], nodes: [{ up: "3d" }] }).rows[0]).toMatchObject({ up: "3d" });
  });
});

describe("a value", () => {
  it("is its text, an object is cut JSON and null is said", () => {
    expect([cellText("online"), cellText(7), cellText(false), cellText(null)]).toEqual(["online", "7", "false", "none"]);
    expect(cellText({ a: 1 })).toBe('{"a":1}');
    expect(cellText({ a: "x".repeat(200) })).toHaveLength(120);
  });

  it("is a meter only when it is plainly a percentage", () => {
    expect(percent("note", "94%")).toBe(94);
    expect(percent("mem", 63.5)).toBe(63.5);
    expect(percent("cpu", 0.03)).toBeNull();      // a share or a count: left as the number it is
    expect(percent("cpu", 130)).toBeNull();
    expect(percent("node", 50)).toBeNull();       // a number in a column not named for a meter
    expect(percent("disk", "150%")).toBeNull();
  });

  it("is a meter by the whole name of its column, with `_pct` or `_percent` after it, and never by a part of a name", () => {
    for (const column of ["cpu", "mem", "memory", "disk", "usage", "util", "CPU", "cpu_pct", "mem_percent", "disk_percent", "usage_pct"]) {
      expect([column, percent(column, 50)]).toEqual([column, 50]);
    }
    // None of these sent a unit: cores, gigabytes, a head count, a load average, a size in use, a count of downloads.
    for (const column of ["maxcpu", "disk_gb", "members", "load", "used", "disk_used", "downloads", "cpu_count", "memo", "utilization", "usage_gb"]) {
      expect([column, percent(column, 50)]).toEqual([column, null]);
    }
    expect(percent("load", "3%")).toBe(3);        // "3%" is the tool's own unit, in any column
  });

  it("says when a read was made in the grain of a rule that runs every few minutes", () => {
    const now = Date.parse("2026-11-06T09:00:00Z");
    expect([0, 59_000, 60_000, 4 * 60_000 + 59_000, 59 * 60_000, 3 * 3_600_000, 47 * 3_600_000, 48 * 3_600_000, 5 * 86_400_000].map((age) => readAgo(now - age, now)))
      .toEqual(["just now", "just now", "1 min ago", "4 min ago", "59 min ago", "3 h ago", "47 h ago", "2 d ago", "5 d ago"]);
    expect(readAgo(now + 5_000, now)).toBe("just now");
  });

  it("is a line when it is two or more readings, as numbers, numeric strings or pairs", () => {
    expect(seriesOf([1, 2, 3])).toEqual([1, 2, 3]);
    expect(seriesOf([[1700000000, "0.5"], [1700000060, "0.7"]])).toEqual([0.5, 0.7]);
    expect(seriesOf([1])).toBeNull();
    expect(seriesOf([1, "x"])).toBeNull();
    expect(seriesOf([1, null, 3])).toBeNull();
    expect(seriesOf("1,2,3")).toBeNull();
  });
});

describe("a column and a value said as the owner reads them", () => {
  const SAVED_TZ = process.env.TZ;
  afterEach(() => { if (SAVED_TZ === undefined) delete process.env.TZ; else process.env.TZ = SAVED_TZ; });

  it("heads a column with words, not its key, and keeps an acronym an acronym", () => {
    expect(["net_worth", "as_of", "percent_spent", "cpu", "vmid", "name", "ms"].map(label))
      .toEqual(["Net worth", "As of", "Percent spent", "CPU", "VMID", "Name", "Ms"]);
  });

  it("draws an ISO timestamp as the owner's local short time, never as the string a tool sent", () => {
    const iso = "2026-11-12T11:00:04.000Z";
    expect(timeOf("checked", iso)).toBe(when(Date.parse(iso)));
    expect(timeOf("checked", "2026-11-13T02:18:23.871607971Z")).toBe(when(Date.parse("2026-11-13T02:18:23.871Z")));
    expect(timeOf("started", "2026-11-12T11:00:04+02:00")).toBe(when(Date.parse("2026-11-12T11:00:04+02:00")));
    expect(timeOf("checked", iso)).not.toMatch(/T11|Z$/);
    // Not a timestamp: left to say what it says. A clock with no zone is nobody's instant, so it is not shifted either.
    for (const other of ["2026-11-12T11:00:04", "11:00:04", "up since 2026-11-12T11:00:04.000Z", "2026-13-45T11:00:04Z"]) expect([other, timeOf("checked", other)]).toEqual([other, null]);
  });

  it("says a number in a column named for its unit with it, and leaves any other number alone", () => {
    expect([["ms", 850], ["response_ms", 41.5], ["MS", 0]].map(([c, v]) => unitOf(c as string, v))).toEqual(["850 ms", "41.5 ms", "0 ms"]);
    for (const [c, v] of [["ms", "850"], ["ms", null], ["ms", Number.NaN], ["items", 3], ["cpu", 850]] as const) expect([c, unitOf(c, v)]).toEqual([c, null]);
  });

  it("says a number in a milliseconds column as a moment, not a duration, once it is an epoch", () => {
    const epoch = 1_731_468_368_000;
    expect(unitOf("updated_ms", epoch)).toBeNull();
    expect(timeOf("updated_ms", epoch)).toBe(when(epoch));
    expect(timeOf("last_seen_ms", epoch)).toBe(when(epoch));
    expect([unitOf("updated_ms", 99_999_999_999), unitOf("response_ms", 850)]).toEqual(["99999999999 ms", "850 ms"]);
    for (const [c, v] of [["ms", 850], ["response_ms", 99_999_999_999], ["updated", epoch], ["items", epoch]] as const) expect([c, timeOf(c, v)]).toEqual([c, null]);
  });

  it("draws a date with no clock as that day, which no zone moves", () => {
    process.env.TZ = "America/Los_Angeles";
    expect(timeOf("date", "2026-11-10")).toBe(new Date(2026, 10, 10).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }));
    expect(timeOf("date", "2026-11-10")).toContain("10");
    expect(timeOf("date", "2026-02-30")).toBeNull();
  });

  it("draws a date exactly as given, tomorrow's and yesterday's included, in a zone west of UTC and one east of it: a due date or a scheduled run is not today", () => {
    const day = (d: number) => new Date(2026, 10, d).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
    // Los Angeles at 6 pm on Nov 12 is already Nov 13 in UTC; Tokyo at 8 am on Nov 13 is still Nov 12 in UTC. Neither moves a date a tool named.
    for (const zone of ["America/Los_Angeles", "Asia/Tokyo", "UTC"]) {
      process.env.TZ = zone;
      expect([zone, ...["2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14"].map((d) => timeOf("date", d))]).toEqual([zone, day(11), day(12), day(13), day(14)]);
    }
  });

  it("draws a month a tool names in its own words as a month", () => {
    expect([timeOf("month", "nov-2026"), timeOf("month", "2026-11"), timeOf("month", "Nov 2026"), timeOf("month", "2026-13")]).toEqual(["Nov 2026", "Nov 2026", null, null]);
  });
});

describe("a result in words that is markdown", () => {
  it("is told from a plain listing, which stays a line each", () => {
    expect(["# Recent tasks (25)\n\n- [OK] vzdump", "- a\n- b", "1. one\n2. two", "the **apps** VM", "| a | b |\n|---|---|\n| 1 | 2 |", "```\ncode\n```"].map(markdownish)).toEqual([true, true, true, true, true, true]);
    expect(["[DIR] Documents\n[FILE] notes.txt", "node1 online", "snake_case_name and 2 * 3", "", "a - b"].map(markdownish)).toEqual([false, false, false, false, false]);
  });
});
