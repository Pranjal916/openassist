/* THE STEPS BLOCK: one quiet line above an answer, "Used 5 tools · 4 s", that opens to each tool the
 * turn called and the gate's word on it. Live it reads "Using tools · 2 so far · read_file", with the thinking mark, and it NEVER OPENS ON
 * ITS OWN: a list growing above the answer pushed the words being read down with every call. It opens when the reader taps it, and stays
 * as they left it (`LiveLine`, the shared collapsed-live-line primitive).
 *
 * ONE COMPONENT, TWO SOURCES: a turn being watched holds `TraceStep[]` and a reopened message holds
 * the `work` spans its session read carried. Both are reduced to the same `Call` here, so a turn does
 * not reword itself when you walk away and come back. The receipt under the answer (`Timeline.tsx`)
 * and the full trace stay where they were; this is the part a reader scans.
 *
 * A TOOL'S NAME IS THE PLUGIN'S and its summary is the model's own arguments: both are untrusted, so both
 * are drawn through `Shown`, which writes out any character that acts.
 *
 * ASKED AND WAITING ARE DIFFERENT WORDS: a call that stopped on a card reads "Asked", and "Waiting"
 * (the one amber) only while that card is still pending. Allowed is a verdict, not a place, so it
 * wears no hue; Refused and Failed are the stop hue. EACH ROW'S OUTCOME IS THE SERVER'S (status, exit code, reason, run time), so a
 * model that over-claims sits beside a ✗ ("Failed · exit 1 · 0.4s"); a call that never ran says so.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { formatDuration } from "../../kernel/lib/format";
import { LiveLine } from "../../kernel/ui/LiveLine";
import { Shown } from "../../kernel/ui/Shown";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { KEY_REFUSED, replaceKeyPath } from "../../kernel/lib/keyRefused";

import type { SpanFrame, TraceStep } from "../../contract/wire";

type Tone = "neutral" | "signal" | "stop";
const TAG: Record<Tone, string> = {
  neutral: "bg-surface-3 text-fg-dim", signal: "bg-signal-soft text-signal", stop: "bg-stop-soft text-stop",
};

export type Call = { tool: string; status?: string | null; allowed?: number | null; about?: string; reason?: string; exit?: number; ran_ms?: number };

type Source = { kind?: string; tool?: string; span_id?: string; status?: string | null; allowed?: number | null;
               input_summary?: string; reason?: string; exit?: number; ran_ms?: number };

/** A plugin's call its service refused for its key (`core/runs/notices.py`'s reason): the row says so and offers the way to a new one, as the Plugins pages do. */
const KEY_REFUSED_REASON = "credential_refused";

/** The tool calls of a list of spans or steps, in the order they ran. A CALL THAT STOPPED ON A CARD AND RAN LATER IS ONE CALL, as the receipt under the answer counts it
 *  (`receiptFacts.receiptOf`): the held row is the card it stopped on, and the later row of the same span is the call itself, so the strip never reads "Used 2 tools" over a
 *  receipt of "1 call". */
export function callsOf(rows: readonly (SpanFrame | TraceStep)[] | undefined): Call[] {
  const calls = ((rows ?? []) as Source[]).filter((row) => row.kind === "tool_call" && row.tool && !isLoaded(row));
  const last = new Map<string, number>();
  calls.forEach((row, i) => { if (row.span_id) last.set(row.span_id, i); });
  return calls.filter((row, i) => !(row.status === "needs_approval" && row.span_id && (last.get(row.span_id) ?? i) > i))
    .map((row) => ({ tool: row.tool ?? "", status: row.status, allowed: row.allowed, about: row.input_summary, ...(row.reason ? { reason: row.reason } : {}),
      ...(row.exit != null ? { exit: row.exit } : {}), ...(row.ran_ms != null ? { ran_ms: row.ran_ms } : {}) }));
}

/** The tool as its plugin names it: `write_file`, not the wire name `mcp__filesystem__write_file`, which the owner never typed and which says the plugin twice
 *  (the row's own plugin is on the receipt line below). The grouping stays on the full name, so two plugins' `search` are two rows. */
const bareTool = (tool: string): string => /^mcp__[^_].*?__(.+)$/.exec(tool)?.[1] ?? tool;
/** The plugin of a wire name, `github` for `mcp__github__get_me`; null for a built-in tool. */
const pluginOf = (tool: string): string | null => /^mcp__([^_].*?)__.+$/.exec(tool)?.[1] ?? null;

const NOT_RUN = "did not run";

/** What became of a call, from its row and never the model's words: the tag, its hue, a short why beside it, and how long it ran when the row recorded it
 *  (an older row did not: it reads as before). */
export function outcomeOf(call: Call, waiting = false): { word: string; tone: Tone; note?: string; took?: string } {
  if (call.status === "needs_approval") {
    return waiting ? { word: "Waiting", tone: "signal" } : { word: "Asked", tone: "neutral" };
  }
  if (call.allowed === 0) return { word: "Refused", tone: "stop", note: NOT_RUN };
  if (call.status === "skipped") return { word: "Skipped", tone: "neutral", note: NOT_RUN };
  const took = call.ran_ms != null ? { took: formatDuration(call.ran_ms) } : {};
  if (call.exit) return { word: "Failed", tone: "stop", note: `exit ${call.exit}`, ...took };
  if (call.status && call.status !== "ok" && call.status !== "running") {
    if (call.reason === KEY_REFUSED_REASON) return { word: KEY_REFUSED.tag, tone: "stop" };
    return { word: "Failed", tone: "stop", ...(call.reason ? { note: call.reason.replace(/_/g, " ") } : {}), ...took };
  }
  return { word: call.allowed === 1 && !took.took ? "Allowed" : "Ran", tone: "neutral", ...took };
}

/** A call's summary, cut to one line until tapped, then whole: the server keeps a long line's tail (`toolsummary._clip`), and the row must not cut it again. */
function About({ text }: { text: string }) {
  const [whole, setWhole] = useState(false);
  return (
    <button type="button" aria-expanded={whole} onClick={() => setWhole(!whole)} data-testid="step-about"
      className={`min-w-0 max-w-full cursor-pointer border-0 bg-transparent p-0 text-left text-fg-dimmer ${whole ? "break-all" : "truncate"}`}>
      <Shown text={text} />
    </button>
  );
}

/** The answer's footer: what the run did, in the server's words from its ledger ("ran a shell command ×3, 1 failed"), never the model's. */
export function DidLine({ lines }: { lines?: readonly string[] }) {
  return lines?.length ? <p data-testid="did" className="m-0 mt-2 text-meta text-fg-dimmer"><Shown text={lines.join(" · ")} /></p> : null;
}

/** Repeats fold into one row ("search_gmail_messages ×2"); a different verdict is its own row. */
function grouped(calls: Call[], waiting: boolean) {
  const rows = new Map<string, { call: Call; n: number; word: string; tone: Tone; note?: string; took?: string }>();
  calls.forEach((call, i) => {
    /* only the newest held call can be the one still pending */
    const pending = waiting && i === calls.length - 1;
    const said = outcomeOf(call, pending);
    const key = `${call.tool}|${said.word}`;
    const seen = rows.get(key);
    if (seen) seen.n += 1; else rows.set(key, { call, n: 1, ...said });
  });
  return [...rows.values()];
}

export function Steps({ calls, live = false, waiting = false, ms }: {
  calls: Call[];
  /** The turn is running now: the line says so and wears the live mark; it still opens only when tapped. */
  live?: boolean;
  /** A card is pending: the last held call reads "Waiting", not "Asked". */
  waiting?: boolean;
  /** How long the turn took, when the server said. */
  ms?: number | null;
}) {
  if (!calls.length) return null;
  const took = ms != null && ms > 0 ? ` · ${formatDuration(ms)}` : "";
  const last = calls[calls.length - 1]!;
  const label = live ? <>Using tools · {calls.length} so far · <span className="font-mono"><Shown text={bareTool(last.tool)} /></span></>
    : `Used ${calls.length} tool${calls.length === 1 ? "" : "s"}${took}`;
  return (
    <LiveLine testId="steps" className="mb-3" live={live} label={label}>
      <ul className="m-0 grid list-none gap-1.5 border-l-2 border-line-hi py-1 pl-3.5 text-body text-fg-dim">
        {grouped(calls, waiting).map(({ call, n, word, tone, note, took }) => (
          <li key={`${call.tool}|${word}`} className="flex flex-wrap items-center gap-2">
            <span className="font-mono"><Shown text={bareTool(call.tool)} />{n > 1 ? ` ×${n}` : ""}</span>
            {n === 1 && call.about ? <About text={call.about} /> : null}
            <span className={`rounded-in px-2 py-0.5 text-meta font-medium ${TAG[tone]}`}>
              <span aria-hidden="true">{tone === "stop" ? "✗ " : word === "Allowed" || word === "Ran" ? "✓ " : ""}</span>{word}
            </span>
            {/* a folded row's time would be its first call's alone */}
            {note || (n === 1 && took) ? <span className="text-meta text-fg-dimmer tnum">{[note, n === 1 ? took : null].filter(Boolean).join(" · ")}</span> : null}
            {word === KEY_REFUSED.tag && pluginOf(call.tool) ? (
              <Link to={replaceKeyPath(pluginOf(call.tool)!)} className="text-meta font-medium text-brand no-underline hover:underline">{KEY_REFUSED.replace}</Link>
            ) : null}
          </li>
        ))}
      </ul>
    </LiveLine>
  );
}
