/* The recent calls as a plain list, newest first: what each did, where it went and what the sentinel did with it, in words, with a way to the run's own trace. The List toggle opens it
 * in place of the map and the strip: the words are what a screen reader and anyone who would rather read than look get. */
import { Link } from "react-router-dom";

import type { OverviewLive, OverviewSpan } from "../../contract/wire";
import { visible } from "../../kernel/lib/visible";
import { clock } from "../../kernel/ui/clock";
import { Shown } from "../../kernel/ui/Shown";
import { KIND, latencyLine, PAGE, pluginTitle, spanRoute, spanTitle, tokensLine, verdictWord } from "./words";

/** A model call is neutral: the sentinel does not see one, so it has no verdict to colour. */
const dot = (s: OverviewSpan): string => (s.kind === "model_call" ? "bg-fg-dimmer" : { allowed: "bg-here", held: "bg-signal-solid", denied: "bg-stop" }[s.verdict]);
const WORD = { allowed: "text-here", held: "text-signal", denied: "text-stop" } as const;
const SHOWN = 200;

export function SpanList({ spans, read }: { spans: OverviewSpan[]; read: OverviewLive }) {
  const provider = (slug: string) => read.providers.find((p) => p.slug === slug)?.name ?? slug;
  const rows = [...spans].sort((a, b) => b.ts - a.ts || b.id - a.id).slice(0, SHOWN);
  return (
    <section aria-label={PAGE.recent} className="card mt-4 p-4">
      <h2 className="m-0 mb-2 text-title font-semibold text-fg">{PAGE.recent}</h2>
      {rows.length === 0 ? <p className="m-0 text-body text-fg-dim">{PAGE.none}</p> : (
        <ol aria-label="Calls in the last hour, newest first" className="m-0 flex max-h-[34rem] list-none flex-col overflow-y-auto p-0">
          {rows.map((s) => (
            <li key={s.id} className="grid min-h-11 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 border-t border-line py-2 first:border-t-0">
              <span className={`size-2 rounded-full ${dot(s)}`} aria-hidden="true" />
              <span className="min-w-0">
                <span className="block truncate text-body font-medium text-fg"><Shown text={spanTitle(s)} />{verdictWord(s) ? <span className={`font-normal ${WORD[s.verdict]}`}> · {verdictWord(s)}</span> : null}</span>
                <span className="block truncate text-meta text-fg-dimmer">
                  {KIND[s.kind]} · <Shown text={spanRoute(s, provider, (name) => pluginTitle(name, read.plugins))} />{s.kind === "model_call" ? ` · ${tokensLine(s)}` : ""}{s.latency_ms ? ` · ${latencyLine(s.latency_ms)}` : ""}
                  {s.plain ? <> · <Shown text={s.plain} /></> : null}
                </span>
              </span>
              <span className="flex items-center gap-3 text-meta text-fg-dimmer">
                <span className="tnum">{clock(s.ts)}</span>
                {s.trace_id ? <Link to={`/chat/run/${encodeURIComponent(s.trace_id)}`} aria-label={`${PAGE.trace}: ${visible(spanTitle(s))}`} className="text-brand no-underline hover:underline">Trace</Link> : null}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
