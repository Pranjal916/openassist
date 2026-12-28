/* THE TRACE, UNFOLDED UNDER THE TURN. One bordered section: a header that says how many of
 * the turn's events are drawn, a time ruler, and one row per span with its bar on the timeline, its verdict, how long it took and its
 * tokens. The dial, the filter chips and the search sit behind one quiet "Filter" button in the
 * header, so they are one tap away and never beside the waterfall unasked. A row opens to
 * what the call was asked, what came back, the verdict and, for a held call, the rule and
 * the reason; the slide-over inspector (`./TurnInspector.tsx`) stays one click away for the
 * detail a row does not carry. Lazy: `Timeline.tsx` loads this, through `TimelineBody.tsx`, only
 * once a reader unfolds a turn.
 *
 * THE WALL: a filter or a search that hides rows says so in the header count ("2 of 6
 * events · filter: policy"), so a filtered trace never reads as the whole one. With nothing
 * hidden the header reads "nothing hidden" and the two counts are equal.
 *
 * A WAITING OR FAILED STEP OPENS ON ITS OWN, and "Jump to what needed you" selects it and
 * scrolls it into view. Rows come from the steps the turn already holds, or from `GET
 * /runs/{id}/trace` for a turn that has none (`./TimelineBody.tsx` reads, `./traceRows.ts` derives).
 */
import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { useHref } from "react-router-dom";

import { useHotkey } from "../../kernel/shell/hotkeys";
import { cycleDial, setDial, useTraceDial } from "../../kernel/lib/tracedial";
import { Chip, Out, Seg } from "../../kernel/ui/kit";
import { Field } from "../../kernel/ui/Field";
import { Icon, type IconName } from "../../kernel/ui/Icon";
import WhereChip from "../../kernel/ui/WhereChip";
import { num } from "../../kernel/lib/format";

import { ChildMark } from "./ChildMark";
import { CallWords } from "./storedText";
import { isOpen, statusWords } from "./subagentwords";
import { passes, ruler, tickWords, traceRows } from "./traceRows";
import { TraceBlocks, TraceLegend } from "./TraceBlocks";
import { withStoredReach } from "./receiptFacts";
import { WebPath } from "./WebPath";
import { READ_OUTSIDE } from "../../kernel/lib/outside";

import type { Approval, SpanFrame, TraceStep } from "../../contract/wire";
import type { TraceDial, TraceFilter, TraceRow } from "../../kernel/lib/traceshape";

const FILTERS: TraceFilter[] = ["all", "tools", "model", "policy", "box"];
const DIAL_OPTIONS = (["quiet", "normal", "everything"] as const)
  .map((key) => ({ key, label: key }));
const KIND_ICON: Record<TraceRow["kind"], IconName> = {
  chat: "spark", tool: "control", prompt: "doc", thinking: "spark",
};
const WHERE_WORDS = { here: "here", sent: "left", box: "in a box" } as const;
const WHERE_DOT = { here: "bg-here", sent: "bg-sent", box: "border border-current" } as const;

/* The page's five columns, and the three it keeps once the section is narrow. */
const COLS = "grid grid-cols-[minmax(13.75rem,1.5fr)_minmax(10rem,2fr)_minmax(7.5rem,1fr)_3.25rem_3.5rem] "
  + "gap-x-3 @max-[43rem]:grid-cols-[minmax(0,1.6fr)_minmax(4.375rem,1fr)_2.875rem]";
const WIDE = "@max-[43rem]:hidden";
const NUM = "text-right font-mono text-body tnum text-fg-dim";

function seconds(ms: number): string {
  return `${(ms / 1000).toFixed(1)} s`;
}

function Where({ where }: { where: TraceRow["where"] }) {
  if (!where) return null;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap font-mono text-body text-fg-dim">
      <i aria-hidden="true" className={`size-[0.4375rem] shrink-0 rounded-full ${WHERE_DOT[where]}`} />
      {WHERE_WORDS[where]}
    </span>
  );
}

function Detail({ row }: { row: TraceRow }) {
  const dt = "pt-0.5 text-eyebrow font-semibold uppercase text-fg-dimmer";
  return (
    <div className="grid gap-4 px-4 pb-4 pl-[2.875rem] pt-1 @min-[43rem]:grid-cols-[minmax(0,1.4fr)_minmax(13.75rem,1fr)]
                    @max-[43rem]:pl-4">
      <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-ui">
        {row.args ? (
          <>
            <dt className={dt}>Arguments</dt>
            <dd className="m-0 min-w-0">
              <pre className="m-0 mb-2.5 whitespace-pre-wrap rounded-in border border-line bg-surface-2
                              px-3 py-2.5 font-mono text-ui [overflow-wrap:anywhere]">{row.args}</pre>
            </dd>
          </>
        ) : null}
        {row.room ? (
          <>
            <dt className={dt}>Ran in</dt>
            <dd className="m-0" data-testid="trace-room">
              <Icon name="room" size={12} className="mr-1 inline-block align-[-0.125rem]" />The sandbox of <b className="font-semibold">{row.room}</b>
              {row.hosts?.length ? <span className="text-fg-dimmer"> · may reach <span className="font-mono">{row.hosts.join(", ")}</span></span> : null}
            </dd>
          </>
        ) : null}
        <dt className={dt}>Output</dt>
        <dd className="m-0 min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{row.out || "—"}</dd>
        {row.step.kind === "model_call" && !row.step.overhead
          ? <CallWords step={row.step} dt={dt} /> : null}
        <dt className={dt}>Verdict</dt>
        <dd className="m-0">{row.verdict}</dd>
        {row.critic ? (
          <>
            <dt className={dt}>Critic</dt>
            <dd data-spec="agents.critic" className="m-0">
              <Icon name="scale" size={12} className="mr-1 inline-block align-[-0.125rem]" />{row.critic}
            </dd>
          </>
        ) : null}
        {row.why ? (<><dt className={dt}>Why</dt><dd className="m-0">{row.why}</dd></>) : null}
        {row.rule ? (
          <><dt className={dt}>Rule</dt><dd className="m-0 font-mono">{row.rule}</dd></>
        ) : null}
      </dl>
      {row.step.kind === "tool_call" && row.step.subagents?.length ? (
        <div className="flex flex-col gap-1.5 @min-[43rem]:col-span-full">
          {row.step.subagents.map((task) => (
            <ChildMark key={task.trace_id} scope={task.scope} outside={task.outside} ended={!isOpen(task.status)}>
              <span className="text-ui text-fg">{task.title || "a background task"}</span>
              <span>{statusWords(task.status)}</span>
              <Out to={`/chat/run/${encodeURIComponent(task.trace_id)}`}>see the work →</Out>
            </ChildMark>
          ))}
        </div>
      ) : null}
      {row.box ? (
        <div className="flex flex-col items-start gap-1 rounded-card border border-line bg-surface px-3 py-2.5">
          <span className="text-eyebrow font-semibold uppercase text-fg-dimmer">The box at this step</span>
          <WhereChip box={row.box} />
        </div>
      ) : null}
    </div>
  );
}

/** The tasks a spawn row started, to link each to its own run: the stored step names them (`subagents`, `core/reads/trace.py`); a row only watched has its answer,
 *  which names the one it started (`{"subagent": id, "title": …}`, `core/subagents/spawn.py`). None for any other row, or an answer that names none. */
function tasksOf(step: TraceStep): { trace_id: string; title?: string | null }[] {
  if (step.kind !== "tool_call" || step.tool !== "spawn") return [];
  if (step.subagents) return step.subagents;
  try {
    const said: unknown = JSON.parse(step.says || "");
    const named = said && typeof said === "object" ? (said as { subagent?: unknown; title?: unknown }) : {};
    return typeof named.subagent === "string" && named.subagent
      ? [{ trace_id: named.subagent, title: typeof named.title === "string" ? named.title : null }] : [];
  } catch {
    return [];
  }
}

function RowView({ row, id, total, open, onToggle }: {
  row: TraceRow; id: string; total: number; open: boolean; onToggle: () => void;
}) {
  const left = total ? (row.atMs / total) * 100 : 0;
  const width = total ? Math.max(0.6, (row.durMs / total) * 100) : 0;
  const tone = row.where === "here" || row.where === "box" ? "here" : row.where === "sent" ? "sent" : undefined;
  const tasks = tasksOf(row.step);
  return (
    <div id={id} data-testid="trace-row" data-key={row.key} data-held={row.held ? "" : undefined}
      className={`relative border-b border-line last:border-b-0 hover:bg-surface-2/70 ${open ? "bg-surface-2" : ""}`}>
      {row.held ? <i aria-hidden="true" className="absolute inset-y-0 left-0 w-[0.1875rem] bg-fg" /> : null}
      <button type="button" onClick={onToggle} aria-expanded={open}
        className={`${COLS} min-h-11 w-full cursor-pointer items-center px-4 text-left
          ${row.sub ? "py-1" : "py-2"}`}>
        <span className={`flex min-w-0 items-center gap-[0.4375rem] ${row.sub ? "pl-[1.375rem]" : ""}`}>
          <Icon name={open ? "chevron-down" : "chevron-right"} size={12} />
          <span className="grid size-[1.375rem] shrink-0 place-items-center rounded-[0.375rem] border
                           border-line bg-surface-2 text-fg-dim">
            <Icon name={KIND_ICON[row.kind]} size={12} />
          </span>
          <span className="min-w-0 grow">
            <b className={`block truncate text-lead ${row.sub ? "font-medium text-fg-dim" : "font-semibold"}`}>
              {row.name}</b>
            <small className="block font-mono text-meta text-fg-dimmer">
              {row.line}
              {row.held ? <> · <em className="not-italic text-fg">needed you</em></> : null}
              {row.room ? <> · <span data-testid="row-room" title="Ran in a sealed sandbox">sandbox {row.room}</span></> : null}
              {row.child ? " · child task" : null}
              {row.outside ? ` · ${READ_OUTSIDE}` : null}
            </small>
          </span>
        </span>
        <span aria-hidden="true" className="relative h-full min-h-[1.125rem]
          bg-[linear-gradient(to_right,var(--line)_0.0625rem,transparent_0.0625rem)] bg-[length:20%_100%]">
          {total && (row.durMs || row.atMs) ? (
            <span className="absolute inset-x-0 top-1/2 -translate-y-1/2">
              <span className="bar big block bg-transparent!">
                <i className="bar-fill" data-tone={tone}
                  style={{ left: `${left.toFixed(2)}%`, right: "auto", width: `${width.toFixed(2)}%` }} />
              </span>
            </span>
          ) : null}
        </span>
        <span className={`${WIDE} flex min-w-0 flex-col gap-px`}>
          <Where where={row.where} />
          <small className={`truncate text-body ${row.stop ? "text-stop" : "text-fg-dim"}`}>
            {row.verdict}</small>
        </span>
        <span className={NUM}>{row.durMs ? seconds(row.durMs) : "—"}</span>
        <span className={`${NUM} ${WIDE}`}>{row.tokens ? num(row.tokens) : "—"}</span>
      </button>
      {/* A SPAWN ROW NAMES EACH TASK IT STARTED, one tap from that task's own run, without opening the row ("child task" led nowhere). */}
      {!open && tasks.length ? (
        <p data-testid="row-children" className="m-0 flex flex-wrap gap-x-3 gap-y-0.5 px-4 pb-2 pl-[2.875rem] text-meta">
          {tasks.map((task) => (
            <Out key={task.trace_id} to={`/chat/run/${encodeURIComponent(task.trace_id)}`}>{task.title || "a background task"} →</Out>
          ))}
        </p>
      ) : null}
      {/* A SIDE CALL SAYS WHERE ITS MODEL IS CHOSEN ("page reader · qwen2.5 · here" led the owner to ask whether a setting was missing): one tap to its Models row. */}
      {row.setting ? (
        <p data-testid="row-setting" className="m-0 px-4 pb-2 pl-[2.875rem] text-meta">
          <Out to={row.setting.to}>{row.setting.words} →</Out>
        </p>
      ) : null}
      {open ? <Detail row={row} /> : null}
    </div>
  );
}

export type TraceProps = {
  approvals?: Approval[]; min: boolean; onMin: (min: boolean) => void; onClose: () => void;
  onInspect?: () => void; traceId?: string | null;
  /** Drawn as a page's own section: nothing to minimise or close, and no way "out" to the conversation, since the page is it. */
  page?: boolean;
  /** The stored thread's copy of a turn this tab watched (`Timeline.tsx`'s `settled`): the blocks lay it over the rows as the receipt does (`withStoredReach`), so
   *  they never say a task is not over under a receipt that has settled. */
  settled?: SpanFrame[];
};

/** `known` is what `TimelineBody.tsx` resolved: the turn's steps, or the trace it read;
 *  `null` while that read is out and `undefined` once it failed. */
export default function TraceSection({ known, live, approvals, min, onMin, onClose, onInspect, traceId, page, settled }:
    TraceProps & { known: TraceStep[] | null | undefined; live: boolean }) {
  const dial = useTraceDial();
  const here = useId();
  const [filter, setFilter] = useState<TraceFilter>("all");
  const [query, setQuery] = useState("");
  const [filtering, setFiltering] = useState(false);
  // `undefined` is "the reader has not chosen": the step that needed them is open meanwhile.
  const [chosen, setChosen] = useState<string | null | undefined>(undefined);
  const [jumped, setJumped] = useState(0);
  const whole = useHref(traceId ? `/chat/run/${encodeURIComponent(traceId)}` : "/chat");

  useHotkey("mod+o", "the trace dial", useCallback(cycleDial, []));
  // Opening a trace out of the quiet dial lifts it, as the page's receipt does.
  useEffect(() => { if (dial === "quiet") setDial("normal"); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const { rows, totalMs } = useMemo(
    () => (known ? traceRows(known, dial, approvals) : { rows: [], totalMs: 0 }),
    [known, dial, approvals]);
  const laid = useMemo(() => (known ? withStoredReach(known as Parameters<typeof withStoredReach>[0], settled as Parameters<typeof withStoredReach>[1]) as TraceStep[] : known),
    [known, settled]);
  const owed = rows.find((r) => r.needs) ?? rows.find((r) => r.held);
  const selected = chosen === undefined ? rows.find((r) => r.needs)?.key ?? null : chosen;
  const domId = (key: string) => `tr-${here}-${key}`;

  useEffect(() => {
    if (!jumped || !owed) return;
    document.getElementById(domId(owed.key))?.scrollIntoView?.({ block: "center" });
  }, [jumped]); // eslint-disable-line react-hooks/exhaustive-deps

  if (dial === "quiet") return null;
  if (known === null) {
    return <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">loading the trace…</p>;
  }
  if (known === undefined) {
    return (
      <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">
        {live ? "no step has landed yet" : "the trace could not be read — reload to try again"}
      </p>
    );
  }
  if (!rows.length) {
    return (
      <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">
        {live ? "no step has landed yet" : "no steps were recorded for this answer"}
      </p>
    );
  }

  const main = rows.filter((r) => !r.sub);
  const shown = rows.filter((r) => passes(r, filter, query));
  const shownMain = shown.filter((r) => !r.sub).length;
  const hidden = shown.length !== rows.length;
  const why = [filter !== "all" ? `filter: ${filter}` : null,
               query ? `search: "${query}"` : null].filter(Boolean).join(" · ") || "filter: all";

  if (min) {
    return (
      <button type="button" onClick={() => onMin(false)} data-testid="trace-min"
        className="mt-2 flex w-full cursor-pointer items-center gap-2.5 rounded-card border border-dashed
                   border-line-hi bg-surface px-3.5 py-2 text-left text-ui text-fg-dim hover:border-fg-dimmer
                   hover:text-fg">
        <Icon name="activity" size={14} />
        <b className="font-semibold text-fg">Trace</b>
        <span className="font-mono tnum">{main.length} events · {(totalMs / 1000).toFixed(1)} s</span>
        <span className="text-fg-dimmer">minimised</span>
        <span className="grow" />
        <Icon name="chevron-up" size={14} /> Expand
      </button>
    );
  }

  const ticks = ruler(totalMs);
  const iconBtn = "grid size-7 shrink-0 cursor-pointer place-items-center rounded-in text-fg-dim hover:bg-surface-2 hover:text-fg";
  return (
    <section aria-label="Trace" data-testid="trace-inline" data-spec="chat.trace.inline"
      style={{ boxShadow: "var(--elev-2)" }} className="card @container mt-2 overflow-hidden leading-normal">
      <header className="flex flex-wrap items-center gap-2.5 border-b border-line py-2.5 pl-4 pr-3">
        {/* On the trace page the section sits under its own "Waterfall" heading; under a turn it is named here. */}
        {page ? null : (
          <h4 className="m-0 flex items-center gap-[0.4375rem] text-lead font-semibold">
            <Icon name="activity" size={14} />Trace</h4>
        )}
        <span data-testid="trace-count" className="inline-flex items-center gap-1.5 font-mono text-body tnum text-fg-dim">
          <Icon name="check" size={12} />{shownMain} of {main.length} events
          {hidden ? ` · ${why}` : " · nothing hidden"}
        </span>
        <span className="grow" />
        {owed ? (
          <button type="button" data-testid="trace-jump"
            onClick={() => { setFilter("all"); setQuery(""); setChosen(owed.key); setJumped(jumped + 1); }}
            className="inline-flex h-[1.375rem] cursor-pointer items-center gap-1 rounded-[0.375rem] border
                       border-line-hi bg-surface px-[0.4375rem] text-body font-semibold hover:bg-surface-2">
            <Icon name="pause" size={12} />Jump to what needed you
          </button>
        ) : null}
        <button type="button" aria-expanded={filtering} aria-controls={`${here}-filter`} onClick={() => setFiltering(!filtering)}
          className="inline-flex h-7 pointer-coarse:h-11 cursor-pointer items-center gap-1.5 rounded-in border-0 bg-transparent px-2
                     text-body font-[550] text-fg-dimmer hover:bg-surface-2 hover:text-fg aria-expanded:bg-brand-soft aria-expanded:text-brand">
          <Icon name="filter" size={14} />Filter
        </button>
        {page ? null : (
          <>
            <button type="button" className={iconBtn} aria-label="Minimise the trace" onClick={() => onMin(true)}>
              <Icon name="minus" size={14} /></button>
            <button type="button" className={iconBtn} aria-label="Close the trace" onClick={onClose}>
              <Icon name="close" size={14} /></button>
          </>
        )}
      </header>
      {filtering ? (
        <div id={`${here}-filter`} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-surface-2 px-4 py-2">
          <Seg small label="Trace dial" options={DIAL_OPTIONS} value={dial}
            onChange={(key: TraceDial) => setDial(key)} />
          <span className="flex flex-wrap items-center gap-1.5">
            {FILTERS.map((name) => (
              <Chip key={name} variant={filter === name ? "on" : "default"} onClick={() => setFilter(name)}>
                {name}</Chip>
            ))}
          </span>
          <Field label="Search spans" labelHidden placeholder="Search spans" value={query}
            onChange={(event) => setQuery(event.target.value)} className="ml-auto w-44" />
        </div>
      ) : null}
      <div className={`${COLS} items-center border-b border-line px-4 py-1.5 text-micro font-semibold
                       uppercase text-fg-dimmer`}>
        <span>span</span>
        <span className="relative h-3">
          {ticks.map((t, i) => (
            /* Every third label on a narrow section, where the column holds three: the rest are still there for the bars to read against. */
            <i key={t} className={`absolute top-0 whitespace-nowrap font-mono normal-case not-italic tracking-normal
                                   ${i ? "-translate-x-1/2" : ""} ${i % 3 ? "@max-[43rem]:hidden" : ""}`}
              style={{ left: `${totalMs ? (t / totalMs) * 100 : 0}%` }}>{tickWords(t)}</i>
          ))}
        </span>
        <span className={WIDE}>verdict</span>
        <span className="text-right">took</span>
        <span className={`text-right ${WIDE}`}>tok</span>
      </div>
      <div className="max-h-[32.5rem] overflow-auto">
        {shown.length ? shown.map((row) => (
          <RowView key={row.key} row={row} id={domId(row.key)} total={totalMs}
            open={selected === row.key}
            onToggle={() => setChosen(selected === row.key ? null : row.key)} />
        )) : <p className="m-0 p-[1.375rem] text-center text-fg-dim">No spans match.</p>}
      </div>
      <TraceLegend />
      {known ? <WebPath steps={known} /> : null}
      {laid ? <TraceBlocks steps={laid} /> : null}
      <footer className="flex flex-wrap items-center gap-2.5 border-t border-line bg-surface-2 px-4 py-2
                         text-body text-fg-dim">
        <span className="grow" />
        {!page && (traceId || onInspect) ? (
          <a href={whole} data-testid="trace-inspect" aria-haspopup={onInspect ? "dialog" : undefined}
            onClick={(event) => {
              if (!onInspect || event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
              event.preventDefault(); onInspect();
            }}
            className="inline-flex cursor-pointer items-center gap-1 text-ui font-semibold text-brand
                       no-underline hover:underline">
            Open the whole conversation <Icon name="arrow-right" size={12} />
          </a>
        ) : null}
      </footer>
    </section>
  );
}
