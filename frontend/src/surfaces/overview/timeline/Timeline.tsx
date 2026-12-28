/* THE TIMELINE: one thin strip under the map, a lane for each run (four, three on a phone, then "+n lanes"), a line for now and a playhead for where the owner has scrubbed to.
 * Dragging across the strip, or the arrow keys, moves the playhead and the map shows the machine as it was; pressing a mark only opens its fields and never moves it.
 * Live is the one button back. */
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

import type { OverviewLive, OverviewSpan } from "../../../contract/wire";
import { clock, clockHMS } from "../../../kernel/ui/clock";
import { Icon } from "../../../kernel/ui/Icon";
import { lanes, type RunView } from "../model";
import { LANES, LANES_PHONE } from "../scale";
import type { Sel } from "../sel";
import { HEAD, TL, duration } from "../words";
import { tOf, ticks, xOf, type Axis } from "./axis";
import { LANE_H, Lane } from "./Lane";
import { ghostTicks, laneOf, steps, type Tone } from "./marks";

const GHOST: Record<Tone, string> = { allowed: "bg-here", denied: "bg-stop", held: "bg-signal-solid", ink: "bg-fg", neutral: "bg-fg-dimmer" };

export type TimelineProps = {
  read: OverviewLive; spans: readonly OverviewSpan[]; views: readonly RunView[]; axis: Axis;
  /** The newest moment the strip draws: now, or a recorded run's last. */
  cut: number; scrub: number | null; setScrub: (t: number | null) => void; recorded: boolean;
  sel: Sel | null; select: (s: Sel) => void; open: boolean; toggleOpen: () => void; narrow: boolean; reduced: boolean;
  earlier: number; earlierMarks: { id: string; t: number; tone: Tone; sel: Sel; label: string }[]; openEarlier: () => void;
};

export default function Timeline(p: TimelineProps) {
  const grid = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState(false);
  /* The strip's width, for where the labels go: read once it is drawn and again when it changes. */
  const [width, setWidth] = useState(800);
  useEffect(() => {
    const el = grid.current;
    if (!el || typeof ResizeObserver !== "function") return;
    const watch = new ResizeObserver(() => setWidth(el.clientWidth || 800));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  const at = p.scrub ?? p.cut;
  const scrubbed = p.scrub !== null;
  const limit = p.narrow ? LANES_PHONE : LANES;
  const { shown, folded } = lanes(p.views, limit, p.open);
  const ctx = { read: p.read, spans: p.spans, cut: p.cut };
  const axisPx = Math.max(200, width - (p.narrow ? 0 : 178));
  const stops = steps(p.spans, p.cut);

  const seek = (e: PointerEvent<HTMLDivElement>): void => {
    const track = grid.current?.querySelector<HTMLElement>("[data-axis]");
    if (!track) return;
    const r = track.getBoundingClientRect();
    const t = tOf(p.axis, (e.clientX - r.left) / r.width);
    if (!p.recorded && t >= p.cut - 1000) p.setScrub(null);
    else p.setScrub(Math.max(p.axis.start, Math.min(p.cut, t)));
  };
  const down = (e: PointerEvent<HTMLDivElement>): void => {
    const target = e.target as Element;
    if (target.closest("button") || !target.closest("[data-track]")) return;
    setDrag(true);
    e.currentTarget.setPointerCapture?.(e.pointerId);
    seek(e);
  };
  const step = (dir: 1 | -1): void => {
    const next = dir > 0 ? stops.find((k) => k.t > at + 150) : [...stops].reverse().find((k) => k.t < at - 150);
    if (!next) { if (dir > 0 && !p.recorded) p.setScrub(null); return; }
    /* A step opens the call it stops at, except on a phone: there the panel is a sheet over the strip and would cover the buttons that step. */
    const open = (): void => { if (!p.narrow) p.select(next.sel); };
    if (!p.recorded && dir > 0 && next.t >= p.cut - 150) { p.setScrub(null); open(); return; }
    p.setScrub(next.t + 100);
    open();
  };
  const key = (e: KeyboardEvent): void => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); step(e.key === "ArrowRight" ? 1 : -1); }
  };
  const live = !p.recorded && !scrubbed;
  const behind = scrubbed && !p.recorded ? HEAD.behind(duration(p.cut - at)) : "";

  return (
    <section aria-label="Timeline" data-block="timeline" className="border-t border-line px-4 pb-3 pt-2 max-nav:px-3" style={{ ["--labw" as string]: "168px" }}>
      <div className="mb-1 flex min-h-8 flex-wrap items-center gap-1.5">
        <button type="button" onClick={() => p.setScrub(p.recorded ? p.axis.start : null)} aria-pressed={live} data-testid="go-live"
          className={`inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-pill border bg-surface px-2.5 py-1 text-meta font-semibold ${live ? "border-brand/40 text-brand" : "border-line text-fg"}`}>
          <i className={`size-[7px] rounded-full ${live ? `bg-live ${p.reduced ? "" : "working-pulse"}` : "bg-fg-dimmer"}`} />
          <span>{p.recorded ? TL.restart : live ? TL.live : TL.back}</span>
        </button>
        <button type="button" aria-label={TL.prev} title={`${TL.prev}  ←`} onClick={() => step(-1)} className="grid size-[30px] cursor-pointer place-items-center rounded-pill border border-line bg-surface p-0"><Icon name="chevron-left" size={14} /></button>
        <button type="button" aria-label={TL.next} title={`${TL.next}  →`} onClick={() => step(1)} className="grid size-[30px] cursor-pointer place-items-center rounded-pill border border-line bg-surface p-0"><Icon name="chevron-right" size={14} /></button>
        <span className="ml-1.5 whitespace-nowrap font-mono text-ui text-fg" data-testid="tl-clock"><b className="font-medium">{clockHMS(at)}</b>{behind ? <span className="ml-1.5 text-fg-dimmer">{behind}</span> : live ? <span className="ml-1.5 text-fg-dimmer">{TL.now}</span> : null}</span>
      </div>
      <div ref={grid} role="slider" tabIndex={0} aria-label={TL.label} aria-valuemin={Math.round(p.axis.start / 1000)} aria-valuemax={Math.round(p.cut / 1000)} aria-valuenow={Math.round(at / 1000)}
        aria-valuetext={clockHMS(at)} data-testid="tl-grid" onKeyDown={key} onPointerDown={down} onPointerMove={(e) => { if (drag) seek(e); }} onPointerUp={() => setDrag(false)} onPointerCancel={() => setDrag(false)}
        className="relative touch-none">
        <div className="grid grid-cols-[var(--labw)_minmax(0,1fr)] gap-x-2.5 max-nav:grid-cols-1">
          <div className="max-nav:hidden" />
          <div data-axis data-track className="relative h-4 cursor-crosshair border-b border-line max-nav:h-9">
            {ticks(p.axis, axisPx, p.recorded ? null : p.cut).map((t) => (
              <span key={t.t} className="absolute top-0 z-[2] -translate-x-1/2 whitespace-nowrap bg-surface px-0.5 font-mono text-[9.5px] text-fg-dimmer" style={{ left: `${t.f * 100}%` }}>{t.seconds ? clockHMS(t.t) : clock(t.t)}</span>
            ))}
            {p.axis.compressed ? <span className="absolute -bottom-0.5 top-0 w-0 border-l-2 border-dotted border-fg-dimmer" style={{ left: `${p.axis.segs[0]!.x1 * 100}%` }} title={TL.compressed} /> : null}
          </div>
        </div>
        {p.axis.compressed || p.earlier > 0 ? (
          <div className="grid grid-cols-[var(--labw)_minmax(0,1fr)] gap-x-2.5 max-nav:grid-cols-1" data-testid="earlier">
            <button type="button" onClick={p.openEarlier} title={TL.earlierHint} className="flex h-5 min-w-0 cursor-pointer items-center border-0 bg-transparent p-0 text-left text-meta font-semibold text-fg-dim hover:text-fg max-nav:h-4">
              <span className="truncate">{TL.earlier(p.earlier)}</span>
            </button>
            <div data-track className="relative cursor-crosshair border-b border-dashed border-line" style={{ height: 20 }}>
              {p.earlierMarks.map((m) => (
                <button key={m.id} type="button" aria-label={m.label} title={m.label} onClick={() => p.select(m.sel)} style={{ left: `${xOf(p.axis, m.t) * 100}%`, top: 3, height: 14 }}
                  className={`absolute w-[3px] -translate-x-px cursor-pointer rounded-[2px] border-0 p-0 after:absolute after:-inset-x-[5px] after:-inset-y-[3px] after:content-[''] ${GHOST[m.tone]}`} />
              ))}
            </div>
          </div>
        ) : null}
        {shown.map((v) => <Lane key={v.run.trace_id} view={v} lane={laneOf(v, ctx)} axis={p.axis} colour={v.colour} sel={p.sel} select={p.select} reduced={p.reduced} />)}
        {folded.length ? (
          <div className="grid grid-cols-[var(--labw)_minmax(0,1fr)] gap-x-2.5 max-nav:grid-cols-1">
            <button type="button" onClick={p.toggleOpen} aria-expanded={false} title={folded.map((f) => f.run.title).join(", ")} className="flex h-5 min-w-0 cursor-pointer items-center border-0 bg-transparent p-0 text-left text-meta font-semibold text-fg-dim hover:text-fg max-nav:h-4">
              <span className="truncate">{TL.moreLanes(folded.length)}</span>
            </button>
            <div className="relative" style={{ height: 20 }}>
              {ghostTicks(folded, ctx).map((g) => (
                <button key={g.id} type="button" aria-label={g.label} title={g.label} onClick={() => p.select(g.sel)} style={{ left: `${xOf(p.axis, g.t) * 100}%`, top: 3, height: 14 }}
                  className={`absolute w-[3px] -translate-x-px cursor-pointer rounded-[2px] border-0 p-0 opacity-40 after:absolute after:-inset-x-[5px] after:-inset-y-[3px] after:content-[''] ${GHOST[g.tone]}`} />
              ))}
            </div>
          </div>
        ) : p.open && p.views.length > limit ? (
          <div className="grid grid-cols-[var(--labw)_minmax(0,1fr)] gap-x-2.5 max-nav:grid-cols-1">
            <button type="button" onClick={p.toggleOpen} aria-expanded className="flex h-5 cursor-pointer items-center border-0 bg-transparent p-0 text-left text-meta font-semibold text-fg-dim hover:text-fg"><span>{TL.foldLanes}</span></button>
            <div style={{ height: 20 }} />
          </div>
        ) : null}
        {shown.length === 0 && folded.length === 0 ? <div style={{ height: LANE_H }} className="flex items-center text-meta text-fg-dimmer max-nav:pt-1">{TL.none}</div> : null}
        {/* The line for now and the playhead, over the tracks and never in the way of a press. */}
        <div className="pointer-events-none absolute bottom-0 left-[calc(var(--labw)+10px)] right-0 top-0 z-[1] max-nav:left-0" aria-hidden="true">
          {!p.recorded ? <div className="absolute -bottom-0.5 top-0 w-0 border-l-[1.5px] border-brand" style={{ left: `${xOf(p.axis, p.cut) * 100}%` }}><span className="absolute -top-px right-[3px] bg-surface px-0.5 font-mono text-[9px] font-semibold text-brand">{TL.now}</span></div> : null}
          {scrubbed || p.recorded ? <div className="absolute -bottom-0.5 -top-0.5 w-0.5 -translate-x-px rounded-sm bg-fg" data-testid="playhead" style={{ left: `${xOf(p.axis, at) * 100}%` }} /> : null}
        </div>
      </div>
    </section>
  );
}

