/* A plugin's recent calls: the gateway's own rows for its tools (`GET /audit?plugin=<name>&limit=20`), newest first, each as a time, a tool,
 * what it was given and an outcome in words. A held call is the card, not a call, so it has no row; Text that came from a call is drawn by `shown`, in its own `<bdi>`: a bidi override or
 * a zero-width character in an argument is written out and cannot reorder the row around it. CALLS IN A ROW THAT ARE THE SAME (the tool, what it was given, the outcome: a space's
 * watch reading every 15 minutes) are ONE ROW with their count and the time of the oldest, so the newest different call is not pushed off the list. */
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { when, whenExact } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Failed, Skeleton } from "../../kernel/ui/State";
import type { CallLine, Calls } from "./types";
import { isCall, NO_CALLS, outcome, shown, toolOf } from "./words";

const SHOWN = 20;

/** Two rows a reader cannot tell apart but by their time: the same tool, given the same, with the same outcome. */
const same = (a: CallLine, b: CallLine) => a.tool === b.tool && a.decision === b.decision && a.rule === b.rule
  && (a.input_digest ?? "") === (b.input_digest ?? "") && Boolean(a.approval_id) === Boolean(b.approval_id) && (a.plain ?? "") === (b.plain ?? "");

/** The rows, newest first, with each run of the same call folded into its newest row, how many it holds and when the oldest of them was. */
export function folded(rows: CallLine[]): { line: CallLine; n: number; oldest: number | null }[] {
  const out: { line: CallLine; n: number; oldest: number | null }[] = [];
  for (const line of rows) {
    const last = out[out.length - 1];
    if (last && same(last.line, line)) {
      last.n += 1;
      last.oldest = line.ts_ms ?? last.oldest;
    } else out.push({ line, n: 1, oldest: line.ts_ms ?? null });
  }
  return out;
}

function Row({ plugin, line, n = 1, oldest = null }: { plugin: string; line: CallLine; n?: number; oldest?: number | null }) {
  const said = outcome(line);
  const time = "font-mono text-meta tnum text-fg-dim whitespace-nowrap";
  const opens = line.known && line.trace_id ? `/chat/run/${encodeURIComponent(line.trace_id)}` : null;
  return (
    <li className="border-t border-line px-4 py-3 first:border-0">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
        {opens ? <Link to={opens} className={`${time} no-underline hover:underline`}>{whenExact(line.ts_ms)}</Link>
          : <span className={time}>{whenExact(line.ts_ms)}</span>}
        <b className="min-w-0 font-mono text-ui font-semibold text-fg [overflow-wrap:anywhere]"><bdi>{line.tool ? shown(toolOf(line.tool, plugin)) : "a call"}</bdi></b>
        {n > 1 ? <span data-testid="call-count" className="text-meta text-fg-dim tnum">{`×${n}`}</span> : null}
        <span className={`ml-auto text-meta ${said.refused ? "text-stop" : "text-fg-dim"}`}>{said.word}</span>
      </div>
      {n > 1 ? <p className="m-0 mt-0.5 text-meta text-fg-dimmer">{`${n} calls the same, since ${when(oldest)}`}</p> : null}
      {line.input_digest ? <p className="m-0 mt-0.5 font-mono text-meta text-fg-dim [overflow-wrap:anywhere]"><bdi>{shown(line.input_digest)}</bdi></p> : null}
      {said.why ? <p className="m-0 mt-0.5 text-meta text-fg-dim [overflow-wrap:anywhere]"><bdi>{shown(said.why)}</bdi></p> : null}
    </li>
  );
}

export function CallsCard({ plugin }: { plugin: string }) {
  /* The stream moves `events` as the gateway writes a row and `approvals` as a card is decided. */
  const events = useRevision("events");
  const approvals = useRevision("approvals");
  const found = useResource<Calls>(
    () => api<Calls>(`/audit?plugin=${encodeURIComponent(plugin)}&limit=${SHOWN}`), [plugin, events, approvals]);
  const rows = (found.data?.lines ?? []).filter(isCall);
  return (
    <section>
      <h2 className="m-0 mb-3 text-title font-semibold">Recent calls</h2>
      <div className="card overflow-hidden">
        {found.error ? <div className="card-pad"><Failed error={found.error} retry={found.reload} read="its calls" /></div>
          : found.first && found.loading ? <div className="card-pad"><Skeleton lines={3} shape="row" /></div>
          : !rows.length ? <p className="m-0 px-4 py-4 text-center text-body text-fg-dim">{NO_CALLS}</p>
          : (
            <ul aria-label="recent calls" className="m-0 list-none p-0">
              {folded(rows).map(({ line, n, oldest }, i) => <Row key={`${line.ts_ms}:${i}`} plugin={plugin} line={line} n={n} oldest={oldest} />)}
            </ul>
          )}
      </div>
      {!found.error && rows.length && found.data?.truncated ? <p className="m-0 mt-2 text-meta text-fg-dimmer">Only the newest are shown.</p> : null}
    </section>
  );
}
