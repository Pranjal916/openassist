/* One lane: the run's dot and name, and its track. The bars are the calls (as long as they took), the ticks the sentinel's rulings, the amber bands the real waits on the owner; a
 * reader's calls sit at half height inside the parent's lane. Everything presses to open its fields; nothing here moves the playhead. */
import type { CSSProperties } from "react";

import { Icon } from "../../../kernel/ui/Icon";
import { Shown } from "../../../kernel/ui/Shown";
import type { RunView } from "../model";
import { same, type Sel } from "../sel";
import { TL, runName } from "../words";
import { xOf, type Axis } from "./axis";
import type { Lane as LaneData, LaneMark, Tone } from "./marks";

const BIG = { model: [4, 11], tool: [8, 3], tick: [2, 16], band: [3, 13], fence: [4, 11] } as const;
const SMALL = { model: [1, 6], tool: [3, 2], tick: [0, 8], band: [0, 8], fence: [1, 6] } as const;
export const LANE_H = 22;

const TONE: Record<Tone, string> = { allowed: "bg-here", denied: "bg-stop", held: "bg-signal-solid", ink: "bg-fg", neutral: "bg-fg-dimmer" };
const BAND = "repeating-linear-gradient(135deg, var(--signal-soft) 0 3px, color-mix(in srgb, var(--signal-solid) 35%, transparent) 3px 5px)";
const FENCE = "repeating-linear-gradient(135deg, var(--brand) 0 1.5px, transparent 1.5px 4px)";

function Mark({ m, axis, colour, on, select, reduced }: { m: LaneMark; axis: Axis; colour: number; on: boolean; select: (s: Sel) => void; reduced: boolean }) {
  const small = m.reader !== null;
  const [y, h] = (small ? SMALL : BIG)[m.kind];
  const top = y + (m.reader === null ? 0 : 4 + m.reader * 8);
  const left = xOf(axis, m.a) * 100;
  const width = m.b === null ? undefined : `max(${m.kind === "band" ? 3 : 6}px, ${(xOf(axis, m.b) - xOf(axis, m.a)) * 100}%)`;
  const pulse = m.fly && !reduced ? "working-pulse" : "";
  const style: CSSProperties = { left: `${left}%`, top, height: h, width, ["--rc" as string]: `var(--c${colour})` };
  const base = "absolute cursor-pointer border-0 p-0 focus-visible:z-10";
  const sel = on ? "outline outline-2 outline-offset-1 outline-fg z-[2]" : "";
  if (m.kind === "model") return <button type="button" data-mark="model" aria-label={m.label} title={m.label} onClick={() => select(m.sel)} style={style} className={`${base} ${sel} ${pulse} rounded-[3px] border bg-brand-soft ${m.fly ? "border-r-2 border-r-brand" : ""}`} />;
  if (m.kind === "tool") return <button type="button" data-mark="tool" aria-label={m.label} title={m.label} onClick={() => select(m.sel)} style={{ ...style, background: "color-mix(in srgb, var(--rc) 55%, transparent)" }} className={`${base} ${sel} ${pulse} rounded-[2px]`} />;
  if (m.kind === "tick") {
    return <button type="button" data-mark="tick" data-tone={m.tone} aria-label={m.label} title={m.label} onClick={() => select(m.sel)} style={{ ...style, transform: "translateX(-1px)" }}
      className={`${base} ${sel} ${m.tone ? TONE[m.tone] : ""} w-[3px] rounded-[2px] after:absolute after:-inset-x-[5px] after:-inset-y-[3px] after:content-['']`} />;
  }
  if (m.kind === "band") {
    return (
      <button type="button" data-mark="band" data-open={m.open} aria-label={m.label} title={m.label} onClick={() => select(m.sel)} style={{ ...style, background: BAND }}
        className={`${base} ${sel} ${pulse} rounded-[3px] border border-signal-solid ${m.open ? "border-r-2" : ""}`}>
        {m.text && !small ? <span className="absolute -top-px left-1 whitespace-nowrap font-mono text-[9px] leading-3 text-signal">{m.text}</span> : null}
      </button>
    );
  }
  return <button type="button" data-mark="fence" aria-label={m.label} title={m.label} onClick={() => select(m.sel)} style={{ ...style, width: 8, background: FENCE }} className={`${base} ${sel} rounded-[3px] border border-dashed border-brand`} />;
}

export function Lane({ view, lane, axis, colour, sel, select, reduced }: { view: RunView; lane: LaneData; axis: Axis; colour: number; sel: Sel | null; select: (s: Sel) => void; reduced: boolean }) {
  const name = runName(view.run);
  const here = same(sel, { k: "run", trace: view.run.trace_id });
  return (
    <div className="grid grid-cols-[var(--labw)_minmax(0,1fr)] gap-x-2.5 max-nav:grid-cols-1" data-lane={view.run.trace_id}>
      <button type="button" title={name} onClick={() => select({ k: "run", trace: view.run.trace_id })} aria-label={`${name}${view.refused ? `, ${TL.refused(view.refused)}` : ""}`} aria-expanded={here}
        className="flex min-w-0 cursor-pointer items-start border-0 bg-transparent p-0 text-left text-meta text-fg-dim">
        <span className="flex h-5 min-w-0 items-center gap-1.5 whitespace-nowrap max-nav:h-4">
          {view.scheduled ? <span className="inline-flex flex-none" style={{ color: `var(--c${colour})` }} title={TL.scheduled}><Icon name="clock" size={11} /></span>
            : <span className="size-2 flex-none rounded-full" style={{ background: `var(--c${colour})` }} />}
          <span className={`min-w-0 truncate font-semibold hover:text-fg ${here ? "text-fg underline" : "text-fg"}`}><Shown text={name} /></span>
        </span>
      </button>
      <div data-track className="relative border-b border-dashed border-line" style={{ height: LANE_H }}>
        {lane.marks.map((m) => <Mark key={m.id} m={m} axis={axis} colour={colour} on={same(sel, m.sel)} select={select} reduced={reduced} />)}
        {lane.refused ? (() => {
          const at = xOf(axis, lane.refused.t);
          /* Past four fifths of the strip the label reads leftward from its tick, so it is never cut by the edge. */
          const flip = at > 0.8;
          return <span className={`pointer-events-none absolute top-1 z-[2] whitespace-nowrap bg-surface px-0.5 text-[9.5px] font-semibold text-stop ${flip ? "mr-[7px]" : "ml-[7px]"}`} style={flip ? { right: `${(1 - at) * 100}%` } : { left: `${at * 100}%` }}>{TL.refused(lane.refused.n)}</span>;
        })() : null}
      </div>
    </div>
  );
}
