/* What a space's block draws from a watch rule's last result (`docs/specs/spaces.md`). There is no mapping language: a block names `columns`, and the result is
 * the tool's `structuredContent`, or `{"text": ...}` for a tool that answers in words, so a text-only rule's one column is `text`.
 *
 * ROWS. A result holds its rows as a list of objects under a key (`{"nodes": [{...}]}`), one line each for words, else the result itself is the row.
 * WHICH list is not the first one: the store keeps a result with its keys sorted (`results.py`), so "first" is alphabetical, and an empty `errors` list
 * would win over the `nodes` that are there. The list is the first whose rows hold one of the block's columns; else the result itself if it holds one;
 * else the first list with a row in it.
 *
 * THE INVARIANT, over the whole result and not over the shapes found so far: every top-level key of a result is DRAWN or NAMED. Drawn is the list the
 * rows came from (all of it: a stats block draws one row, so a list of several is named), a key a column reads from the result itself, and the words of
 * a result in words. Named is every other key that holds something (not null, "", [] or {}: `false` and 0 are an answer, since `ok: false` and `online: 0` are how a tool says it failed), in one neutral line, as `key (count)` for a list
 * and `key: text` for anything else, cut, eight at most and then "and N more". The page does not guess which key means trouble, so `failed`, `error`,
 * `count` and `page` are alike. A result with nothing to draw says "Nothing came back" only when it holds nothing at all, else what it holds; every list empty beside counts alone is
 * said to be empty ("No transactions."), with a count said only when it is not 0 ("No transactions here (total: 57)."), and anything else beside an empty list (an error, a flag, text) is the answer and is said as it is.
 * A column a row lacks is drawn as a dash, or left out of a quiet line. Nothing is ever drawn blank. Every value is a stranger's, so a caller draws it through `Shown`. */
import type { SpaceBlockDef } from "../../contract/wire";
import { when } from "../lib/format";

export type Row = Record<string, unknown>;

/** Past this many rows a block says how many it left out, so a long listing cannot take the page. */
export const MAX_ROWS = 50;

const isRow = (v: unknown): v is Row => typeof v === "object" && v !== null && !Array.isArray(v);

/** A key the row itself holds: `in` would walk the prototype, and a column may be named `constructor`. */
export const has = (row: Row, column: string): boolean => Object.hasOwn(row, column);

/** The result is words alone. */
export const isWords = (data: Row): boolean => Object.keys(data).length === 1 && typeof data.text === "string";

/** Every list of objects the result holds, by its key (an empty one too). */
const listsOf = (data: Row): [string, Row[]][] =>
  Object.entries(data).filter((entry): entry is [string, Row[]] => Array.isArray(entry[1]) && entry[1].every(isRow));

/** The rows to draw, and the key of the list they came from (none when they are words, or the result itself). */
function choose(data: Row, columns: readonly string[]): { rows: Row[]; from: string | null } {
  if (isWords(data)) return { rows: String(data.text).split("\n").map((line) => line.trim()).filter(Boolean).map((text) => ({ text })), from: null };
  const lists = listsOf(data);
  const holds = (row: Row) => columns.some((c) => has(row, c));
  const named = lists.find(([, list]) => list.some(holds));
  if (named) return { rows: named[1], from: named[0] };
  if (holds(data)) return { rows: [data], from: null };
  const some = lists.find(([, list]) => list.length > 0);
  if (some) return { rows: some[1], from: some[0] };
  return { rows: lists.length > 0 ? [] : [data], from: null };
}

export const rowsOf = (data: Row, columns: readonly string[] = []): Row[] => choose(data, columns).rows;

/** A value as text. An object or a list is its compact JSON, cut; `null` is said, not left empty. */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "string") return value === "" ? "(empty)" : value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  const json = JSON.stringify(value) ?? "";
  return json.length > 120 ? `${json.slice(0, 119)}…` : json;
}

/** The whole names a column has when its number is a share of something, with `_pct` or `_percent` after any of them. A part of a name is not enough:
 *  `maxcpu` is a count of cores, `disk_gb` gigabytes, `members` a head count and `load` an average, and none of them sent a unit. */
const METER = /^(cpu|mem|memory|disk|usage|util)(_pct|_percent)?$/i;

/** A value that is a percentage the owner can trust to be one: "94%" in any column, or a number over 1 up to 100 in a column named as above
 *  (a fraction like 0.03 could be a share or a count, so it stays a number). */
export function percent(column: string, value: unknown): number | null {
  if (typeof value === "string") {
    const hit = /^\s*(\d+(?:\.\d+)?)\s*%\s*$/.exec(value);
    return hit && Number(hit[1]) <= 100 ? Number(hit[1]) : null;
  }
  return typeof value === "number" && value > 1 && value <= 100 && METER.test(column) ? value : null;
}

/** A list of numbers to draw as a line: finite numbers, numeric strings or `[x, y]` pairs, two at least. */
export function seriesOf(value: unknown): number[] | null {
  if (!Array.isArray(value) || value.length < 2) return null;
  const point = (p: unknown): number => (typeof p === "number" ? p : typeof p === "string" && p.trim() !== "" ? Number(p) : NaN);
  const points = value.map((p) => point(Array.isArray(p) ? p[1] : p));
  return points.every(Number.isFinite) ? points : null;
}

const names = (list: string[]): string => (list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`);

const empty = (value: unknown): boolean =>
  value === null || value === undefined || value === ""
  || (Array.isArray(value) && value.length === 0) || (isRow(value) && Object.keys(value).length === 0);

/** Whether a result holds nothing at all: every key null, "", [] or {}. */
export const nothingIn = (data: Row): boolean => Object.values(data).every(empty);

/** One key of a result in a sentence: a list by its count, anything else by its text, cut. A stranger's words, so a caller draws it through `Shown`. */
const entry = ([key, value]: [string, unknown]): string => {
  if (Array.isArray(value)) return `${key} (${value.length})`;
  const text = cellText(value);
  return `${key}: ${text.length > 80 ? `${text.slice(0, 79)}…` : text}`;
};

/** The keys, eight at most and then how many more, so a sorted `warnings` that is the ninth is not dropped in silence. */
const said = (entries: [string, unknown][]): string => {
  const shown = entries.slice(0, 8).map(entry);
  return entries.length > shown.length ? `${shown.join(", ")} and ${entries.length - shown.length} more` : names(shown);
};

/** The sentence for a result whose every list is empty and whose other keys are counts alone (`{"total": 0, "transactions": []}`): that it is empty, with the counts said only when one is not 0
 *  ("No transactions here (total: 57)"). An error, a flag or any text beside an empty list is not this: it stays the answer, said as it is. Null for any other shape. */
function emptied(data: Row): string | null {
  const lists = listsOf(data);
  if (lists.length === 0 || lists.some(([, list]) => list.length > 0)) return null;
  const rest = Object.entries(data).filter(([key, value]) => !lists.some(([name]) => name === key) && !empty(value));
  if (!rest.every(([, value]) => typeof value === "number")) return null;
  const what = names(lists.map(([key]) => key.replaceAll("_", " ")));
  return rest.some(([, count]) => count !== 0) ? `No ${what} here (${said(rest)}).` : `No ${what}.`;
}

/** `rows` to draw; `none`, the sentence for why there is nothing to draw; `left`, the keys of the result that are not drawn here (see the invariant above),
 *  so a block never reads as the whole answer when it is not. */
export type Reading = { rows: Row[]; none: string | null; left: string | null };

/** The rows a block draws, or the sentence for why there is nothing to draw, and what it leaves out. A stats block reads the result itself, then its first row. */
export function reading(block: SpaceBlockDef, data: Row): Reading {
  const { rows: chosen, from } = choose(data, block.columns);
  const stats = block.kind === "stats";
  const rows = stats ? [{ ...chosen[0], ...data }] : chosen;
  if (!rows.some((row) => block.columns.some((c) => has(row, c)))) {
    return { rows, left: null, none: Object.values(data).every(empty) ? "Nothing came back from the tool."
      : isWords(data) ? `The tool answered in words, so the only column it has is text. This widget reads ${names(block.columns)}.`
      : emptied(data) ?? `The tool's answer has no ${names(block.columns)}. It has ${said(Object.entries(data))}.` };
  }
  const list = from !== null && !(stats && chosen.length > 1) ? from : null;
  const read = from === null || stats ? block.columns : [];     // columns read from the result itself
  const left = Object.entries(data).filter(([key, value]) => key !== list && !read.includes(key) && !(isWords(data) && key === "text") && !empty(value));
  return { rows, none: null, left: left.length ? localTimes(`The tool's answer also has ${said(left)}, not drawn here.`) : null };
}

/** When a read was made, in the grain a rule that runs every few minutes is worth: "just now", "4 min ago", "3 h ago", "2 d ago". */
export function readAgo(at: number, now: number = Date.now()): string {
  const minutes = Math.max(0, Math.floor((now - at) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  return minutes < 2880 ? `${Math.floor(minutes / 60)} h ago` : `${Math.floor(minutes / 1440)} d ago`;
}

/** The columns of a console feed whose value is a sentence somebody said: a list or status row draws no header, so the row says whose words they are ("Last said: ..."). */
export const LABELLED: ReadonlySet<string> = new Set(["last_said"]);

/** A column's key as the heading the owner reads: `unit_price` is "Unit price", `cpu` is "CPU". */
export function label(column: string): string {
  const words = column.replace(/[_-]+/g, " ").trim().split(" ").filter(Boolean).map((w) => (/^(cpu|ram|ip|id|vmid|url|dns|vm|ssh|tls|api|ci|io|os)$/i.test(w) ? w.toUpperCase() : w));
  return words.length ? words.join(" ").replace(/^./, (c) => c.toUpperCase()) : column;
}

const ISO_MOMENT = String.raw`\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})`;
const ISO_TIME = new RegExp(`^${ISO_MOMENT}$`);
const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const SHORT_DAY = { month: "short", day: "numeric", year: "numeric" } as const;

/** A date with no clock is a day, drawn from its parts so no zone moves it: "2026-11-13" is Nov 13 whoever reads it and wherever, and a date a tool names is the date it says (a due date or a
 *  scheduled run can be tomorrow). Null for a date no calendar has. */
function dayWords(value: string): string | null {
  const [, y, m, d] = ISO_DAY.exec(value) ?? [];
  const day = new Date(Number(y), Number(m) - 1, Number(d));
  if (day.getFullYear() !== Number(y) || day.getMonth() !== Number(m) - 1 || day.getDate() !== Number(d)) return null;
  return day.toLocaleDateString(undefined, SHORT_DAY);
}

/** `nov-2026` and `2026-11` are November 2026; a tool names a month as it likes. */
function monthWords(value: string): string | null {
  const named = /^([a-z]{3})-(\d{4})$/i.exec(value);
  const numbered = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(value);
  const month = named ? MONTHS.indexOf(named[1]!.toLowerCase()) : numbered ? Number(numbered[2]) - 1 : -1;
  const year = named?.[2] ?? numbered?.[1];
  return month < 0 || !year ? null : `${MONTHS[month]![0]!.toUpperCase()}${MONTHS[month]!.slice(1)} ${year}`;
}

/** A count of milliseconds at or above this (March 1973 as an epoch) is a moment and below it a duration: no response time is that long and no timestamp that early. */
const EPOCH_MS = 1e11;
const MS_COLUMN = /(^|_)ms$/i;

/** A value that is a moment or a day, said as one: an ISO timestamp as the owner's local short time, a date with no clock as that day (`dayWords`), a month as "Nov 2026". A column the console itself
 *  names `when` or `at` (a feed's rows) holds an epoch in milliseconds, said as "4 min ago", and so does a column named for milliseconds (`updated_ms`) when its number is a moment and not a duration (`EPOCH_MS`),
 *  said as the local short time. A rule's result is a stranger's and says what it says: only a string that is wholly one of these shapes, and a number no count reaches in those columns, is read as a time. */
export function timeOf(column: string, value: unknown): string | null {
  if (typeof value === "number") {
    if (!Number.isFinite(value) || value < EPOCH_MS) return null;
    return /^(when|at)$/.test(column) ? readAgo(value) : MS_COLUMN.test(column) ? when(value) : null;
  }
  if (typeof value !== "string") return null;
  if (ISO_TIME.test(value)) {
    const ms = Date.parse(value.replace(/(\.\d{3})\d+/, "$1"));
    return Number.isNaN(ms) ? null : when(ms);
  }
  return ISO_DAY.test(value) ? dayWords(value) : monthWords(value);
}

/** A number in a column named for milliseconds (`ms`, `response_ms`) said with its unit: a bare 850 under a service does not say what it counts. Only below `EPOCH_MS`: a number at or above it in
 *  such a column (`updated_ms`) is a moment, which `timeOf` says, and "1731468368000 ms" would call it a duration. */
export const unitOf = (column: string, value: unknown): string | null =>
  typeof value === "number" && Number.isFinite(value) && value < EPOCH_MS && MS_COLUMN.test(column) ? `${value} ms` : null;

/** A text with each ISO timestamp in it said as the owner's local short time. */
export const localTimes = (text: string): string => text.replace(new RegExp(ISO_MOMENT, "g"), (iso) => timeOf("", iso) ?? iso);

/** Whether a result in words is markdown (a heading, a list, a table, a code block, bold), so a tile draws it as the chat does; a plain listing (`[DIR] a`) is not, and stays a line each. */
export const markdownish = (text: string): boolean =>
  /^(#{1,6}\s|\s*[-*]\s|\s*\d+\.\s|```|>\s)/m.test(text) || /\*\*[^*\n]+\*\*/.test(text) || /^\s*\|.*\|\s*\n\s*\|?\s*:?-+/m.test(text);
