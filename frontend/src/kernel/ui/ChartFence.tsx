/* A ```chart fence from a model answer, drawn with the product's own charting layer.
 *
 * The body is untrusted model output. The contract with `Markdown.tsx` is the one every fence
 * has: anything that fails to parse or validate renders as the literal code block it would
 * have been anyway, never a throw and never a partial chart over garbage. The happy path is a
 * small JSON spec:
 *
 *   {"title": "…", "shape": "bar"|"line"|"area", "unit": "money"|"count"|"ms"|"share",
 *    "x": ["…", …], "series": [{"label": "…", "points": [n, …]}, …]}
 *
 * Everything visual is inherited, not re-decided: hues come from `Chart.tsx`'s fixed `HUES`
 * order, the legend is `Chart.tsx`'s `Key`, animation is off because `Plot` turns it off, and
 * figures format through `UNITS`.
 *
 * Caps (6 series, 48 points) are the palette's own limits: there are only six hues, so a
 * seventh series is dropped rather than drawn in an invented colour, and a model that wants
 * 200 points is drawing a table, not a chart. Extra data is truncated silently rather than
 * refused: a chart of the first 48 is more useful than a code block of all 200.
 */
import { HUES, Key, Plot } from "./Chart";
import { UNITS, type Metrics, type Unit } from "./metrics";

const MAX_SERIES = 6;
const MAX_POINTS = 48;

/** The spec's `count` uses the `tokens` formatter (plain figures, compact axis). `share` expects
 *  0..1 ratios. */
const UNIT_OF: Record<string, Unit> = {
  money: UNITS.money,
  count: UNITS.tokens,
  ms: UNITS.ms,
  share: UNITS.share,
  x: UNITS.times,
};

type Spec = {
  title: string;
  shape: "line" | "area" | "bar";
  unit: Unit;
  x: string[];
  series: { label: string; points: (number | null)[] }[];
};

/** Null on ANY doubt. The caller renders the raw block; a wrong chart is worse than
 *  no chart, because a chart looks checked. */
function parse(body: string): Spec | null {
  let raw: unknown;
  try {
    raw = JSON.parse(body);
  } catch {
    return null;
  }
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return null;
  const o = raw as Record<string, unknown>;

  const x = Array.isArray(o.x) ? o.x.slice(0, MAX_POINTS).map((v) => String(v)) : null;
  if (!x || !x.length) return null;

  const seriesIn = Array.isArray(o.series) ? o.series.slice(0, MAX_SERIES) : null;
  if (!seriesIn || !seriesIn.length) return null;

  const series: Spec["series"] = [];
  for (const item of seriesIn) {
    if (typeof item !== "object" || item === null) return null;
    const s = item as Record<string, unknown>;
    if (!Array.isArray(s.points)) return null;
    series.push({
      label: String(s.label ?? `series ${series.length + 1}`),
      points: s.points.slice(0, x.length).map((p) => {
        // Null on any doubt: null/undefined, empty strings and booleans are not numbers the
        // model intended, and Number(null) and Number("") are both 0, which would fabricate a
        // baseline point. Numeric strings still coerce.
        const n = typeof p === "number" ? p
          : typeof p === "string" && p.trim() !== "" ? Number(p)
          : NaN;
        return Number.isFinite(n) ? n : null;
      }),
    });
  }

  const shape = o.shape === "line" || o.shape === "area" || o.shape === "bar"
    ? o.shape : "bar";
  return {
    title: typeof o.title === "string" ? o.title : "",
    shape,
    unit: UNIT_OF[String(o.unit ?? "")] ?? UNITS.tokens,
    x,
    series,
  };
}

function sum(points: (number | null)[]): number | null {
  const real = points.filter((p): p is number => p !== null);
  return real.length ? real.reduce((a, b) => a + b, 0) : null;
}

/** The categorical x-axis rides the bucket field. `tick()`/`longLabel()` in Chart.tsx pass any
 *  key they cannot read as a date straight through, so "Netflix" survives untouched, which is
 *  why no fork of Plot is needed. */
function asMetrics(spec: Spec): Metrics {
  return {
    series: "chart", by: null, bucket: "item", days: 0, since_ms: 0, until_ms: 0,
    tz: "", utc_offset_minutes: 0, unit: "", value_of: "",
    buckets: spec.x.map((key, i) => ({ key, start_ms: i, end_ms: i })),
    groups: [], truncated: false, omitted_groups: 0, totals: {},
  };
}

export default function ChartFence({ body }: { body: string }) {
  const spec = parse(body);
  if (!spec) {
    /* Same classes as Markdown.tsx's own fence: a spec this file cannot vouch for is
       a code sample, presented exactly as if nobody had claimed it was a chart. */
    return (
      <pre className="scroll-x bg-surface-2 rounded-sm p-3 my-2">
        <code className="font-mono text-xs text-fg">{body}</code>
      </pre>
    );
  }

  const slices = spec.series.map((s, i) => ({
    key: `s${i}`,
    label: s.label,
    color: HUES[i]!,
    at: (j: number) => s.points[j] ?? null,
    total: sum(s.points),
  }));

  return (
    <figure className="my-3 mx-0">
      {spec.title ? (
        <figcaption className="font-mono text-[0.66rem] uppercase tracking-[0.12em]
                               text-fg-dimmer mb-2">
          {spec.title}
        </figcaption>
      ) : null}
      <Key slices={slices} unit={spec.unit} shape={spec.shape} />
      <Plot data={asMetrics(spec)} slices={slices} unit={spec.unit} shape={spec.shape}
        height={180} name={spec.title || "chart"} />
    </figure>
  );
}
