/* WHETHER A COST FIGURE IS A PRICE, for one model call: the server's rule (`core/cost/pricestate.py`), which folds every list of runs, agents, models
 * and tasks into a `Price` state, spelled here for the pages that hold the calls themselves (the chat's receipt and trace, the Overview's call
 * panel). `frontend/tests/fixtures/price-rule.json` holds the two to one table of rows.
 *
 * A call that left this machine, read or wrote tokens and recorded no cost was NOT PRICED: an endpoint declared free of charge records 0
 * (`core/cost/metering.event_for`) and the price book holds no zero rate, so that zero is no price, never a measured $0. A call that recorded
 * neither a cost nor where it ran is not priced either, and is never said to have gone to a free endpoint. Only a call that was made says anything:
 * a run's closing row (a pause, a stop, an error), a resume's stamp and a crash's row carry no provider, no status of a call, or no tokens.
 */

/** The fields of a row (a live span, a stored step, a task's call) the rule reads. `local` is `events.on_machine`: true it stayed, false it left, absent nobody recorded. */
export type PricedRow = {
  kind?: string; provider?: string | null; status?: string | null; local?: boolean | null; cost?: number | null;
  tokens_in?: number | null; cache_read?: number | null; tokens_out?: number | null;
};

/** The words a figure says for calls with no price, wherever it is drawn. */
export const NOT_PRICED = "not priced";

/** Whether a row is a model call that was made: it names the provider it reached and ended as a call ends (`ok`, or `truncated` at its length cap). */
export function madeCall(row: PricedRow): boolean {
  return row.kind === "model_call" && Boolean(row.provider) && ["ok", "truncated"].includes(row.status ?? "ok");
}

/** Why a model call has no price: `free` it left for an endpoint declared free of charge, `unsaid` it recorded neither a price nor where it ran. Null when it
 *  has a price, stayed here, read and wrote nothing (a provider that reported no usage is the usage line's), or is no call. */
export function noPrice(row: PricedRow): "free" | "unsaid" | null {
  if (!madeCall(row) || row.local === true || Number(row.cost || 0)) return null;
  if (Number(row.tokens_in || 0) + Number(row.cache_read || 0) + Number(row.tokens_out || 0) <= 0) return null;
  return row.local === false ? "free" : "unsaid";
}

/** The hover of a "not priced" figure, from how many of its calls left for a free endpoint and how many recorded no place; undefined when every call is priced.
 *  "Declared free of charge" is said only of a call that recorded it left. */
export function notPricedWhy(free: number, unsaid: number): string | undefined {
  if (!free && !unsaid) return undefined;
  const calls = (n: number) => (n === 1 ? "A call" : `${n} calls`);
  return [free ? `${calls(free)} went to an endpoint declared free of charge, so no price is recorded.` : "",
    unsaid ? `${calls(unsaid)} recorded no price, and not where ${unsaid === 1 ? "it" : "they"} ran.` : "",
    "The tokens are real."].filter(Boolean).join(" ");
}
