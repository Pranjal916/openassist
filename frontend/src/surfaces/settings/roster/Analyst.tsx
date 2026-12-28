/* The analyst in Settings › Security (`agents.analyst`): its card with the Run button, and the findings it
 * wrote: fixed rules over the day's logs, and one model ask. The card and the first five
 * findings sit under the roster; `/advanced/agents/analyst` draws the whole panel and every finding.
 *
 * EVERY FIGURE IS `GET /analyst/findings`'s (the weekly check's, `GET /analyst/status`'s), and what no run carries is a dash. The button posts
 * `/analyst/run`, which only queues the job for the clock; the findings arrive on the next read, which the
 * existing event stream triggers (never a timer). While the scheduler holds the occurrence the button is
 * disabled and says "Reading the day…".
 */
import { useCallback, useState } from "react";
import type { ReactNode } from "react";

import { api } from "../../../kernel/lib/api";
import { num } from "../../../kernel/lib/format";
import { useRevision } from "../../../kernel/lib/stream";
import { useResource } from "../../../kernel/lib/useResource";
import type { Resource } from "../../../kernel/lib/useResource";
import { Icon } from "../../../kernel/ui/Icon";
import { Button, Pill } from "../../../kernel/ui/kit";
import { Mark } from "../../../kernel/ui/Mark";
import { SEEDED, STAGES, askedWords, controlsNote, controlsValue, evidenceWords, lasted, logName, phaseAOnly, rowsTotal, seededWord, sourceWords, tierCounts, tierIcon, stamp } from "./words";
import type { AnalystControls, AnalystRead, Finding } from "./types";

export type Analyst = {
  read: Resource<AnalystRead>; running: boolean; pressError: string | null; run: () => void;
  /** The weekly check's newest result (`GET /analyst/status`), or null while it has not arrived or could not be read. */
  controls: AnalystControls | null;
};

/** The analyst's read and its one action. Skipped (no request) while `enabled` is false, so a roster
 *  that does not name the analyst never asks for it. */
export function useAnalyst(enabled: boolean): Analyst {
  const events = useRevision("events");
  const schedule = useRevision("schedule");
  const read = useResource<AnalystRead | null>(
    () => enabled ? api<AnalystRead>("/analyst/findings") : Promise.resolve(null),
    [events, schedule, enabled]) as Resource<AnalystRead>;
  const status = useResource<{ controls: AnalystControls } | null>(
    () => enabled ? api<{ controls: AnalystControls }>("/analyst/status") : Promise.resolve(null),
    [events, schedule, enabled]);
  const [pressing, setPressing] = useState(false);
  const [pressError, setPressError] = useState<string | null>(null);
  const { reload } = read;
  const run = useCallback(() => {
    setPressing(true);
    setPressError(null);
    api("/analyst/run", { method: "POST" })
      .then(reload)
      .catch((caught: unknown) => setPressError(caught instanceof Error ? caught.message : String(caught)))
      .finally(() => setPressing(false));
  }, [reload]);
  return { read, running: pressing || read.data?.state === "running", pressError, run, controls: status.data?.controls ?? null };
}

/** Run now, as both the card and the page header draw it. */
export function RunButton({ analyst, label = "Run the analyst now" }: { analyst: Analyst; label?: string }) {
  return (
    <Button primary onClick={analyst.run} busy={analyst.running}
      busyLabel={<span className="inline-flex items-center gap-1.5"><Mark size={14} state="thinking" />Reading the day…</span>}>
      <span className="inline-flex items-center gap-1.5"><Icon name="play" size={12} />{label}</span>
    </Button>
  );
}

const STAT = "flex min-w-0 flex-col gap-[0.1875rem] border-r border-line px-4 py-3.5 last:border-r-0";

function Stat({ label, value, note }: { label: string; value: ReactNode; note: ReactNode }) {
  return (
    <div className={STAT}>
      <span className="font-mono text-eyebrow uppercase text-fg-dimmer">{label}</span>
      <b className="num font-mono text-num font-medium">{value}</b>
      <small className="text-meta text-fg-dim">{note}</small>
    </div>
  );
}

const SEC = "m-0 mb-2.5 font-mono text-eyebrow uppercase text-fg-dimmer";

function RowsRead({ rows }: { rows: Record<string, number> }) {
  const top = Math.max(1, ...Object.values(rows));
  return (
    <div>
      <h4 className={SEC}>Rows read, by log</h4>
      <ul className="m-0 flex list-none flex-col gap-[0.4375rem] p-0 text-meta">
        {Object.entries(rows).map(([log, n]) => (
          <li key={log} className="grid grid-cols-[6.875rem_1fr_3.125rem] items-center gap-2.5">
            <span>{logName(log)}</span>
            <span className="h-1 overflow-hidden rounded-full bg-surface-3">
              <i className="block h-full bg-fg" style={{ width: `${(n / top) * 100}%` }} />
            </span>
            <b className="num text-right font-mono font-medium">{num(n)}</b>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Controls({ controls }: { controls: AnalystControls | null }) {
  return (
    <div>
      <h4 className={SEC}>The weekly controls</h4>
      <ul className="m-0 flex list-none flex-col gap-[0.4375rem] p-0 text-meta">
        {SEEDED.map(([rule, words]) => (
          <li key={rule} className="flex items-center gap-2">
            <Icon name={controls?.missed.includes(rule) ? "alert" : "check"} size={14} /><span>seeded {words}</span>
            <b className="ml-auto font-mono text-eyebrow uppercase text-fg-dimmer">{seededWord(controls, rule)}</b>
          </li>
        ))}
      </ul>
      <p className="mt-2.5 mb-0 text-meta text-fg-dim">
        Once a week the analyst plants these in a copy of the day's logs and counts what its rules catch.
        {controls?.state === "none" ? " It has not run yet." : ""}
      </p>
    </div>
  );
}

/** The card: header with the button, four figures, the stages, and (on the agent's own page) the logs it
 *  read. `data-spec="agents.analyst"` is the panel's region id. */
export function AnalystPanel({ analyst, full }: { analyst: Analyst; full?: boolean }) {
  const { data, error } = analyst.read;
  const run = data?.run ?? null;
  const total = rowsTotal(run);
  const why = phaseAOnly(run);
  return (
    <section data-spec="agents.analyst" className="card min-w-0">
      <header className="flex flex-wrap items-center gap-2.5 border-b border-line px-4 py-3">
        <h3 className="m-0 inline-flex items-center gap-1.5 text-title font-bold">
          <Icon name="spark" size={14} />The analyst
        </h3>
        <span className="text-meta text-fg-dimmer">nightly · on demand · never acts</span>
        <div className="ml-auto"><RunButton analyst={analyst} /></div>
      </header>
      <div className="grid grid-cols-2 border-b border-line lg:grid-cols-4">
        <Stat label="Last run" value={run ? stamp(run.finished_ms ?? run.started_ms) : "—"}
          note={run ? `${lasted(run)} · ${askedWords(run)}` : "never run"} />
        <Stat label="Rows read" value={num(total)}
          note={run ? `${Object.keys(run.rows_read).length} logs, by fixed rules` : "—"} />
        <Stat label="Findings" value={data && run ? data.findings.length : "—"}
          note={data && run ? tierCounts(data) : "—"} />
        <Stat label="Negative controls" value={controlsValue(analyst.controls)} note={controlsNote(analyst.controls)} />
      </div>
      {error ? <p className="m-0 px-4 py-2.5 text-meta text-fg-dim">Could not read the analyst: {error}</p> : null}
      {analyst.pressError ? (
        <p role="alert" className="m-0 px-4 py-2.5 text-meta text-fg-dim">
          Could not start the analyst: {analyst.pressError}
        </p>
      ) : null}
      {data?.state === "failed" ? (
        <p className="m-0 px-4 py-2.5 text-meta text-fg-dim">The last run failed: {data.failure}</p>
      ) : null}
      {why ? <p className="m-0 px-4 py-2.5 text-meta text-fg-dim">Phase A only ran: {why}</p> : null}
      {full ? (
        <div className="grid grid-cols-1 gap-5 px-4 py-3.5 lg:grid-cols-2">
          {run ? <RowsRead rows={run.rows_read} /> : <p className="m-0 text-meta text-fg-dim">No log has been read yet.</p>}
          <Controls controls={analyst.controls} />
        </div>
      ) : null}
      <div className="grid grid-cols-1 border-t border-line lg:grid-cols-3">
        {STAGES.map((s, i) => (
          <div key={s} className={`flex gap-2.5 px-4 py-3 text-meta border-line last:border-r-0 lg:border-r
                                   ${i === 0 ? "text-fg" : "text-fg-dimmer"}`}>
            <span className={`num grid size-5 shrink-0 place-items-center rounded-full border text-micro
                              ${i === 0 ? "border-fg bg-fg text-bg" : "border-line-hi"}`}>{i + 1}</span>
            <p className="m-0">{s}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

function FindingRow({ f }: { f: Finding }) {
  const [badge, title] = sourceWords(f);
  return (
    <li data-tier={f.tier} data-source={f.source} className="flex items-start gap-3 border-b border-line px-4 py-3 text-ui last:border-b-0">
      <span className={`inline-flex w-24 shrink-0 items-center gap-1.5 pt-0.5 font-mono text-eyebrow uppercase
                        ${f.tier === "note" ? "text-fg-dim" : "text-fg"}`}>
        <Icon name={tierIcon(f)} size={14} />{f.tier}
      </span>
      <div className="min-w-0 grow">
        <p className={`m-0 mb-0.5 ${f.tier === "critical" || f.tier === "warning" ? "font-semibold" : ""}`}>{f.what}</p>
        <p className="m-0 mb-0.5 text-meta text-fg-dimmer [overflow-wrap:anywhere]">{evidenceWords(f.evidence)}</p>
        <p className="m-0 text-meta text-fg-dim">{f.suggested_action}</p>
      </div>
      <Pill title={title}>{badge}</Pill>
    </li>
  );
}

/** The findings card: the first `limit` rows on the roster, every row on the agent's own page. */
export function FindingsCard({ analyst, limit, heading }: { analyst: Analyst; limit?: number; heading: string }) {
  const { data, loading } = analyst.read;
  const ran = data?.run ? stamp(data.run.finished_ms ?? data.run.started_ms) : null;
  const rows = limit === undefined ? data?.findings ?? [] : (data?.findings ?? []).slice(0, limit);
  return (
    <section className="card min-w-0">
      <header className="flex items-center gap-2.5 border-b border-line px-4 py-3">
        <h3 className="m-0 text-title font-bold">{heading}{ran ? ` · ${ran}` : ""}</h3>
      </header>
      {rows.length ? (
        <ul className="m-0 list-none p-0">{rows.map((f) => <FindingRow key={f.id} f={f} />)}</ul>
      ) : (
        <p className="m-0 px-4 py-3.5 text-meta text-fg-dim">
          {loading && !data ? "Reading…"
            : data?.state === "none" || !data?.run
              ? "The analyst has not run yet. It runs nightly, or press Run the analyst now."
              : "Nothing to report."}
        </p>
      )}
    </section>
  );
}
