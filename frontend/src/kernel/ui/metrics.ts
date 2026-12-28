/* The chart layer's `Metrics` envelope and the formatters that read it: the part of the
 * charting layer with no charting library in it.
 *
 * The envelope is never fetched from an API: no `/api/v1/metrics` route exists in `core/`. Its
 * only producer is `ChartFence.tsx`'s `asMetrics()`, which synthesizes one from a ```chart
 * fenced block's JSON spec in a model answer.
 *
 * The split from `Chart.tsx` is by dependency, not by topic. Importing a value from
 * `ui/Chart.tsx`, even a formatter, drags recharts into the importer's chunk, so importers of
 * `compact` (`TurnInspector.tsx`, `TimelineBody.tsx`) must not pay for a chart library to
 * format a number. The envelope, the units and the number formatting live here and cost
 * nothing; anything that renders through recharts stays in `Chart.tsx`, which loads only
 * inside the lazy `ChartFence.tsx` chunk.
 */
import { num, pct, usd } from "../lib/format";

/** One (bucket, group) cell. Every series shares `bucket`/`value`/`events`; the rest are
 *  optional per-series extras the envelope defines but no producer fills today:
 *  `ChartFence`'s `asMetrics()` leaves `groups` empty. */
export type MetricPoint = {
  bucket: string;
  value: number | null;
  events: number;
  cost?: number;
  tokens_in?: number;
  tokens_out?: number;
  cache_read?: number;
  cache_write?: number;
  avg_ms?: number;
  max_ms?: number;
  samples?: number;
};

export type MetricGroup = { key: string; total: number | null; points: MetricPoint[] };

export type Metrics = {
  series: string;
  by: string | null;
  bucket: string;
  days: number;
  since_ms: number;
  until_ms: number;
  tz: string;
  utc_offset_minutes: number;
  unit: string;
  value_of: string;
  buckets: { key: string; start_ms: number; end_ms: number }[];
  groups: MetricGroup[];
  truncated: boolean;
  omitted_groups: number;
  totals: Record<string, number | null>;
};

/** Two formatters per unit: `axis` is terse enough for a tick, `figure` is the honest one used
 *  in the legend and the tooltip. */
export type Unit = {
  axis: (n: number | null | undefined) => string;
  figure: (n: number | null | undefined) => string;
};

/** One compact count for every badge and tick: 1.5M, 9.3k, 12k. */
export function compact(n: number): string {
  const abs = Math.abs(n);
  if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(abs >= 10_000_000 ? 0 : 1)}M`;
  if (abs >= 1_000) return `${(n / 1_000).toFixed(abs >= 10_000 ? 0 : 1)}k`;
  return String(Math.round(n * 100) / 100);
}

export const UNITS: Record<"money" | "tokens" | "ms" | "times" | "share", Unit> = {
  money: {
    axis: (n) => (n === null || n === undefined ? "—" : `$${compact(n)}`),
    figure: usd,
  },
  tokens: {
    axis: (n) => (n === null || n === undefined ? "—" : compact(n)),
    figure: num,
  },
  ms: {
    axis: (n) => (n === null || n === undefined ? "—" : n === 0 ? "0"
      : n < 1000 ? `${Math.round(n)}ms`
      : `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}s`),
    figure: (n) => (n === null || n === undefined ? "—"
      : n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${Math.round(n)}ms`),
  },
  times: {
    axis: (n) => (n === null || n === undefined ? "—" : `${n.toFixed(1)}x`),
    figure: (n) => (n === null || n === undefined ? "n/a" : `${n.toFixed(2)}x`),
  },
  share: { axis: (n) => pct(n, 0), figure: (n) => pct(n, 1) },
};
