/* THE FOUR FIGURES AT THE HEAD OF A TURN'S TRACE PAGE, and the sentinel's decisions as a list, both read off the steps the trace holds. Pure:
 * steps in, numbers out; a figure the steps do not carry is absent rather than zero where zero would claim a measurement.
 */
import type { TraceStep } from "../../contract/wire";
import { cachedShare, usd } from "../../kernel/lib/format";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { madeCall, NOT_PRICED, noPrice } from "../../kernel/lib/price";

type Call = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;

export type Stats = {
  /** Seconds from the first call's start to the last call's end; null when no step is timed. */
  wallMs: number | null;
  /** The turn's own model calls that were made: a side call (`overhead`), a closing row, a pause and a resume's stamp are not among them. */
  models: number;
  tools: number;
  /** What the turn's own calls read and wrote, as the receipt counts them: `tokensIn` is the part not from the cache (a step's `tokens_in`), so what they read is
   *  it plus `cached`, and the cache share is the receipt's "reused". */
  tokensIn: number;
  tokensOut: number;
  cached: number;
  /** The side calls (the safety check, a summary) and everything they read and wrote, beside the turn's own figures. */
  sideCalls: number; sideTokens: number;
  /** Every call's cost, side calls' and tools' included. */
  cost: number;
  /** Model calls that recorded no price (`kernel/lib/price.noPrice`): `cost` says nothing of them. `unpricedUnsaid` recorded no place either. */
  unpriced: number; unpricedUnsaid: number;
};

export function statsOf(steps: readonly TraceStep[]): Stats {
  const calls = steps.filter((s): s is Call => s.kind === "model_call" && madeCall(s));
  const models = calls.filter((s) => !s.overhead);
  const side = calls.filter((s) => s.overhead);
  const tools = new Set(steps.filter((s) => s.kind === "tool_call" && !isLoaded(s)).map((s) => (s as { span_id?: string }).span_id ?? ""));
  const sum = (list: Call[], pick: (s: Call) => number | undefined) => list.reduce((n, s) => n + Number(pick(s) || 0), 0);
  const stamped = steps.flatMap((s) => (s.kind === "model_call" || s.kind === "model_skip" || s.kind === "tool_call") && s.ts
    ? [Number(s.ts) - Number(s.latency_ms || 0), Number(s.ts)] : []);
  const toolCost = steps.reduce((n, s) => n + (s.kind === "tool_call" ? Number((s as { cost?: number }).cost || 0) : 0), 0);
  const why = calls.map(noPrice);
  return {
    wallMs: stamped.length ? Math.max(...stamped) - Math.min(...stamped) : null,
    models: models.length, tools: tools.size,
    tokensIn: sum(models, (s) => s.tokens_in), tokensOut: sum(models, (s) => s.tokens_out), cached: sum(models, (s) => s.cache_read),
    sideCalls: side.length, sideTokens: sum(side, (s) => s.tokens_in) + sum(side, (s) => s.cache_read) + sum(side, (s) => s.tokens_out),
    cost: sum(calls, (s) => s.cost) + toolCost,
    unpriced: why.filter(Boolean).length, unpricedUnsaid: why.filter((said) => said === "unsaid").length,
  };
}

/** `1.2k` for a thousand and over, as the prototype writes the tokens in. */
export const kilo = (n: number): string => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

/** The words for it: "25% cached", a share of what the model read (the fresh part plus the cached part, so never over a hundred), or "this turn" when nothing was cached. */
export function cachedWords(stats: { tokensIn: number; cached: number }): string {
  if (!stats.cached) return "this turn";
  return `${cachedShare(stats.tokensIn + stats.cached, stats.cached) ?? 0}% cached`;
}

/** The cost figure: dollars, "not priced" for calls that recorded no price, and both when a turn had both. Never $0 for calls nobody priced. */
export function costWords(stats: Pick<Stats, "cost" | "unpriced">): string {
  if (!stats.unpriced) return usd(stats.cost);
  return stats.cost ? `${usd(stats.cost)} + ${stats.unpriced} ${NOT_PRICED}` : NOT_PRICED;
}

/** The tokens figure's label: the turn's own calls, and what its side calls read and wrote beside them, so the figure and the cache share are the receipt's. */
export function tokensLabel(stats: Pick<Stats, "sideCalls" | "sideTokens">): string {
  if (!stats.sideCalls) return "tokens read / written";
  return `tokens read / written · ${kilo(stats.sideTokens)} more in ${stats.sideCalls} side call${stats.sideCalls === 1 ? "" : "s"}`;
}
