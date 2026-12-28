/* Charts: one component that renders a `Metrics` envelope. The envelope is never fetched (no
 * `/api/v1/metrics` route exists); its only producer is `ChartFence.tsx`'s `asMetrics()`, which
 * synthesizes one from a ```chart fenced block's JSON spec in a model answer.
 *
 * Every series shares a `buckets` x-axis and a list of `groups` whose `points` are
 * index-aligned with it, so a caller chooses only which number off each point to draw and in
 * what shape. That choice is a `Slice[]`, a named, coloured accessor, and the plot, the legend
 * and the tooltip all read the same list: one definition per series, so the swatch in the
 * legend and the stroke on the line cannot drift apart.
 *
 * Rules this file holds so no caller has to remember them:
 *   · Nothing animates. `isAnimationActive={false}` on every mark: recharts animates by
 *     default, and the motion budget here is empty.
 *   · Colour comes from `--c1`…`--c6` in fixed order and follows the entity, never its rank
 *     within a filtered view. There is no seventh hue (`ChartFence` drops a seventh series).
 *     Those six colour a series and never a state, and the four meaning hues are never a
 *     series colour.
 *   · Grid and axes are recessive solid hairlines. Figures are tabular.
 */
import {
  Area, Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip,
  XAxis, YAxis, type TooltipContentProps,
} from "recharts";

import { Mono } from "./kit";
import type { Metrics, Unit } from "./metrics";

/* The envelope and the units live in `./metrics`, which has no charting library in it, so a
   view that only needs a formatter does not pull in recharts. This file is the part that
   draws. */

/* Searched, not chosen: see tokens.css before replacing any of them. Fixed order, and the
   index is the entity's, not the row's. Exported for `ChartFence`, the one renderer outside
   this file that draws series, so the two cannot disagree about hue one. */
export const HUES = [
  "var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "var(--c6)",
] as const;

/** A named series: what it is called, what colour carries it, and how to read its number out
 *  of bucket `i`. The colour lives on the slice rather than being looked up by index at paint
 *  time, which makes "colour follows the entity" true by construction. */
export type Slice = {
  key: string;
  label: string;
  color: string;
  at: (i: number) => number | null;
  /** The whole-window figure, for the legend. */
  total: number | null;
};



/** Bucket keys are `YYYY-MM-DD` or `YYYY-MM-DD HH:00` in local time. Parsed field by field
 *  rather than handed to `new Date(string)`, which reads a bare date as UTC midnight and would
 *  draw yesterday's label on today's bar west of Greenwich. */
function parts(key: string): { y: number; m: number; d: number; time: string } | null {
  const [date, time] = key.split(" ");
  const [y, m, d] = (date ?? "").split("-").map(Number);
  if (!y || !m || !d) return null;
  return { y, m, d, time: time ?? "" };
}

function tick(key: string, bucket: string): string {
  const p = parts(key);
  if (!p) return key;
  if (bucket === "hour") return p.time || key;
  return new Date(p.y, p.m - 1, p.d)
    .toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function longLabel(key: string, bucket: string): string {
  const p = parts(key);
  if (!p) return key;
  const day = new Date(p.y, p.m - 1, p.d)
    .toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  return bucket === "hour" ? `${day}, ${p.time}` : day;
}

/** Rendered for two or more series, above the plot so identity is known before the marks are
 *  read. The label and the figure wear text tokens; only the swatch is the hue. */
export function Key({ slices, unit, shape }: { slices: Slice[]; unit: Unit; shape: Shape }) {
  if (slices.length < 2) return null;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 mb-2 p-0 m-0 list-none">
      {slices.map((slice) => (
        <li key={slice.key} className="flex items-baseline gap-1.5 min-w-0">
          <span aria-hidden="true"
            className={`inline-block shrink-0 ${shape === "line" ? "w-3 h-0.5" : "w-2 h-2 rounded-sm"}`}
            style={{ background: slice.color }} />
          <span className="text-xs text-fg-dim truncate max-w-[22ch]">{slice.label}</span>
          <Mono dim>{unit.figure(slice.total)}</Mono>
        </li>
      ))}
    </ul>
  );
}

/** One tooltip listing EVERY series at that x, read off our own slices rather than off
 *  recharts' payload — so a series that is zero (or null) in this bucket still gets a row
 *  instead of silently vanishing from the readout. Values lead, labels follow. */
function Readout({ label, slices, index, unit, bucket }: {
  label: string; slices: Slice[]; index: number; unit: Unit; bucket: string;
}) {
  return (
    <div className="border border-line rounded-sm bg-surface-2 px-2 py-1.5 shadow-none">
      <div className="font-mono text-[0.68rem] uppercase tracking-[0.12em] text-fg-dimmer mb-1">
        {longLabel(label, bucket)}
      </div>
      {slices.map((slice) => (
        <div key={slice.key} className="flex items-baseline gap-2">
          <span aria-hidden="true" className="inline-block w-3 h-0.5 shrink-0"
            style={{ background: slice.color }} />
          <span className="font-mono text-xs tnum text-fg">{unit.figure(slice.at(index))}</span>
          <span className="text-xs text-fg-dim truncate max-w-[20ch]">{slice.label}</span>
        </div>
      ))}
    </div>
  );
}

export type Shape = "line" | "area" | "bar";

type Row = Record<string, number | string | null>;

const AXIS_TICK = { fill: "var(--fg-dimmer)", fontSize: "0.68rem", fontFamily: "var(--mono)" };
/** Solid, one step off the surface. Never dashed — a dashed grid reads as a threshold. */
const HAIRLINE = { stroke: "var(--line)" };

/**
 * Wide charts scroll inside their own container: the inner div claims a minimum width per
 * bucket, so many buckets overflow into this horizontal scroller and not the page body, which
 * never scrolls sideways.
 */
export function Plot({ data, slices, unit, shape = "line", height = 200, name = "chart" }: {
  data: Metrics; slices: Slice[]; unit: Unit; shape?: Shape; height?: number; name?: string;
}) {
  const rows: Row[] = data.buckets.map((b, i) => {
    const row: Row = { bucket: b.key };
    for (const slice of slices) row[slice.key] = slice.at(i);
    return row;
  });

  const perBucket = shape === "bar" ? 26 : 16;
  const minWidth = Math.max(320, data.buckets.length * perBucket);

  return (
    <div className="scroll-x">
      <div style={{ minWidth: `${minWidth}px` }}>
        <ResponsiveContainer width="100%" height={height}>
          {/* `accessibilityLayer` makes the tooltip keyboard-reachable: it puts `tabindex=0` and
              `role="application"` on the plot, and the arrow keys then walk the buckets showing
              the same readout a pointer would. `title`/`desc` are needed once that is on: a
              focus stop announced as "application" with no name is a dead end for a screen
              reader. */}
          <ComposedChart data={rows} accessibilityLayer
            title={name}
            desc={`${slices.length} series — ${slices.map((s) => s.label).join(", ")} — `
              + `over ${data.buckets.length} ${data.bucket} buckets in ${data.tz}. `
              + "Use the arrow keys to read each bucket."}
            margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid {...HAIRLINE} strokeDasharray="0" vertical={false} />
            <XAxis dataKey="bucket" tickLine={false} axisLine={HAIRLINE} tick={AXIS_TICK}
              minTickGap={24} interval="preserveStartEnd"
              tickFormatter={(key: string) => tick(key, data.bucket)} />
            <YAxis width={52} tickLine={false} axisLine={false} tick={AXIS_TICK}
              tickFormatter={unit.axis} />
            <Tooltip isAnimationActive={false}
              cursor={shape === "bar" ? { fill: "var(--surface-2)" } : HAIRLINE}
              content={(props: TooltipContentProps) => {
                const index = rows.findIndex((row) => row.bucket === props.label);
                if (!props.active || index < 0) return null;
                return <Readout label={String(props.label)} slices={slices} index={index}
                  unit={unit} bucket={data.bucket} />;
              }} />

            {slices.map((slice, index) => {
              const last = index === slices.length - 1;
              if (shape === "bar") {
                return (
                  /* The 2px surface-coloured stroke is the gap between stacked segments and between
                     neighbouring bars, separating them without a border's worth of ink. */
                  <Bar key={slice.key} dataKey={slice.key} name={slice.label} stackId="one"
                    fill={slice.color} stroke="var(--surface)" strokeWidth={2}
                    maxBarSize={24} radius={last ? [4, 4, 0, 0] : undefined}
                    isAnimationActive={false} />
                );
              }
              if (shape === "area") {
                return (
                  <Area key={slice.key} dataKey={slice.key} name={slice.label} stackId="one"
                    stroke={slice.color} strokeWidth={2} fill={slice.color} fillOpacity={0.1}
                    isAnimationActive={false} />
                );
              }
              return (
                <Line key={slice.key} dataKey={slice.key} name={slice.label}
                  /* Dots only while the buckets are countable. A series that ran on one day of the
                     window is a single point with null on both sides, and a dotless line draws
                     nothing for it, so it would vanish from the plot while its figure sits in
                     the legend. Past 32 buckets dots are a smear, so they stop. Each carries a
                     1.5px surface ring so two series crossing stay legible. */
                  dot={data.buckets.length <= 32
                    ? { r: 2.5, fill: slice.color, stroke: "var(--surface)", strokeWidth: 1.5 }
                    : false}
                  stroke={slice.color} strokeWidth={2} strokeLinecap="round"
                  strokeLinejoin="round"
                  /* A null is "no data", not zero: joining across it would draw a line through a
                     fact the data stated. */
                  connectNulls={false}
                  activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)", fill: slice.color }}
                  isAnimationActive={false} />
              );
            })}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
