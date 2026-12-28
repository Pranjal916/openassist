/* What a lane draws for a run: a bar for each call (as long as it took), a tick where the sentinel ruled, an amber band for each real wait on the owner, and the readers' own calls at half height
 * in the same lane. Pure, so a test holds each rule: a mark is a span, a decision or a wait the read carries. */
import type { OverviewLive, OverviewSpan } from "../../../contract/wire";
import { shortTool } from "../../../kernel/lib/pluginName";
import { callsOf, decisionsOf, familyOf, markKind, markTime, readersOf, spanKey, startOf, waitsOf, type MarkKind, type RunView } from "../model";
import type { Sel } from "../sel";
import { MARK_WORD, TL, spanTitle } from "../words";

export type Tone = "allowed" | "denied" | "held" | "ink" | "neutral";
export type LaneMark = {
  id: string; kind: "model" | "tool" | "tick" | "band" | "fence"; tone: Tone | null; a: number; b: number | null; fly: boolean; open: boolean;
  /** `null` draws on the run's own row; 0 and 1 are the two half-height rows its readers share. */
  reader: number | null; sel: Sel; label: string; text: string | null;
};
export type Lane = { marks: LaneMark[]; refused: { n: number; t: number } | null };

const TONE: Record<MarkKind, Tone> = { allowed: "allowed", approved: "allowed", held: "held", denied: "denied", "sent-back": "neutral" };

type Ctx = { read: OverviewLive; spans: readonly OverviewSpan[]; cut: number };

/** One run's marks, and its readers', up to `cut` (now, or the moment scrubbed to): a call not begun by `cut` is not there, and one still going at `cut` is drawn as far as it. */
export function laneOf(view: RunView, { read, spans, cut }: Ctx): Lane {
  const kids = readersOf(read.runs);
  const decisions = decisionsOf(read.decided);
  const waits = waitsOf(read);
  const marks: LaneMark[] = [];
  let lastRefused = -Infinity;
  const parked = view.phase === "waiting";
  /* THE END COMES FIRST, so it is drawn under the calls: a call that ends with its run sits on the tick, and the tick's reach is wider than the tick. A run parked on the owner has not ended (the stamp is
     of the leg that stopped), so it has no end: its own band says it waits, from the moment it parked, where no card does. */
  if (view.run.ended_ts !== null && view.run.ended_ts <= cut && !parked) {
    marks.push({ id: `e${view.run.trace_id}`, kind: "tick", tone: "ink", a: view.run.ended_ts, b: null, fly: false, open: false, reader: null, sel: { k: "run", trace: view.run.trace_id }, label: "run ended", text: null });
  }
  if (parked && !waits.some((w) => w.trace_id === view.run.trace_id && w.to === null)) {
    const from = view.run.ended_ts ?? view.run.started_ts;
    if (from <= cut) marks.push({ id: `p${view.run.trace_id}`, kind: "band", tone: null, a: from, b: cut, fly: false, open: true, reader: null, sel: { k: "run", trace: view.run.trace_id }, label: TL.open, text: null });
  }

  const draw = (trace: string, reader: number | null, run: RunView["run"]): void => {
    const mine = spans.filter((s) => s.trace_id === trace);
    const seen = (s: OverviewSpan): boolean => startOf(s) <= cut;
    for (const s of mine.filter((x) => x.kind === "model_call" && seen(x))) {
      const end = Math.min(s.ts, cut);
      marks.push({ id: `m${s.id}`, kind: "model", tone: null, a: startOf(s), b: end, fly: s.ts > cut, open: false, reader, sel: { k: "span", key: spanKey(s) }, label: `${spanTitle(s)} · ${s.tokens_in + s.tokens_out} tokens`, text: null });
    }
    for (const c of callsOf(mine).filter((x) => seen(x.span) || markTime(x.span) <= cut)) {
      const s = c.span, kind = markKind(c, decisions), t = markTime(s);
      if (kind === "allowed" || kind === "approved") {
        marks.push({ id: `t${s.id}`, kind: "tool", tone: null, a: startOf(s), b: Math.min(s.ts, cut), fly: s.ts > cut, open: false, reader, sel: { k: "span", key: spanKey(s) }, label: spanTitle(s), text: null });
      }
      if (t <= cut) marks.push({ id: `k${s.id}`, kind: "tick", tone: TONE[kind], a: t, b: null, fly: false, open: false, reader, sel: { k: "span", key: spanKey(s) }, label: `${spanTitle(s)} · ${MARK_WORD[kind]}`, text: null });
      if (kind === "denied" && t <= cut) lastRefused = Math.max(lastRefused, t);
    }
    for (const w of waits.filter((x) => x.trace_id === trace && x.from <= cut)) {
      const open = w.to === null || w.to > cut;
      const end = open ? cut : w.to!;
      marks.push({ id: `w${w.id}`, kind: "band", tone: null, a: w.from, b: end, fly: false, open, reader, sel: w.span_id ? { k: "span", key: spanKey({ trace_id: w.trace_id, span_id: w.span_id, id: w.id }) } : { k: "run", trace },
                   label: open ? TL.open : TL.waited(end - w.from), text: open ? null : TL.waited(end - w.from) });
    }
    const f = view.run.trace_id === trace ? view.flying : view.readers.find((k) => k.run.trace_id === trace)?.flying ?? null;
    if (f?.tool && f.tool_ts !== null && f.tool_ts <= cut) marks.push({ id: `f${trace}`, kind: "tool", tone: null, a: f.tool_ts, b: cut, fly: true, open: false, reader, sel: { k: "run", trace }, label: shortTool(f.tool, f.plugin), text: null });
    else if (f && (f.last === "routed" || f.last === "delta")) {
      const from = Math.max(run.started_ts, ...mine.map((s) => s.ts));
      marks.push({ id: `fm${trace}`, kind: "model", tone: null, a: from, b: cut, fly: true, open: false, reader, sel: { k: "run", trace }, label: f.model ?? "model call", text: null });
    }
  };

  draw(view.run.trace_id, null, view.run);
  (kids.get(view.run.trace_id) ?? []).filter((k) => k.started_ts <= cut).forEach((k, i) => {
    draw(k.trace_id, i % 2, k);
    if (k.ended_ts !== null && k.ended_ts <= cut) {
      marks.push({ id: `r${k.trace_id}`, kind: "fence", tone: null, a: k.ended_ts, b: null, fly: false, open: false, reader: i % 2, sel: { k: "return", trace: k.trace_id }, label: "fenced data returned", text: null });
    }
  });
  return { marks, refused: view.refused && lastRefused > -Infinity ? { n: view.refused, t: lastRefused } : null };
}

/** The ticks of a lane folded away: one ghost tick for each call the sentinel ruled on, so the day's shape stays in view. */
export function ghostTicks(views: readonly RunView[], { read, spans, cut }: Ctx): { id: string; t: number; tone: Tone; sel: Sel; label: string }[] {
  const decisions = decisionsOf(read.decided);
  const kids = readersOf(read.runs);
  return views.flatMap((v) => {
    const family = new Set(familyOf(v.run.trace_id, kids));
    return callsOf(spans.filter((s) => family.has(s.trace_id ?? ""))).filter((c) => markTime(c.span) <= cut).map((c) => {
      const kind = markKind(c, decisions);
      return { id: `g${c.span.id}`, t: markTime(c.span), tone: TONE[kind], sel: { k: "span", key: spanKey(c.span) } as Sel, label: `${v.run.title} · ${spanTitle(c.span)} · ${MARK_WORD[kind]}` };
    });
  });
}

/** The spans, in the order the arrow keys step through them: each model call and each tool call's ruling, oldest first, up to `cut`. */
export function steps(spans: readonly OverviewSpan[], cut: number): { t: number; sel: Sel }[] {
  return [
    ...spans.filter((s) => s.kind === "model_call").map((s) => ({ t: s.ts, sel: { k: "span", key: spanKey(s) } as Sel })),
    ...callsOf(spans).map((c) => ({ t: markTime(c.span), sel: { k: "span", key: spanKey(c.span) } as Sel })),
  ].filter((k) => k.t <= cut).sort((a, b) => a.t - b.t);
}
