/* WHICH MODELS A PICKER OFFERS: the ones that can be used. A model the router says it cannot serve (no key for it, switched off) and a model that was
 * asked and answered "the router does not serve this" (dead, 404) or refused the key are not usable, and a picker keeps them out of its list, behind one "Show unavailable" row, with
 * the reason beside each. A model that is only cooling (busy, a 503, a rate limit) is coming back and stays on the list, disabled, with when. THE ENDPOINT'S OWN WORD HIDES, NEVER
 * WIDENS: nothing here makes a model usable that the endpoint did not offer, and a picker whose listing could not be read hides nothing. */

/** One row of `GET /models` as far as usability goes. `health` is what the chain remembers of the model when it was asked. */
export type Usability = {
  id: string; available?: boolean; unavailable_why?: string | null;
  health?: { available: boolean; reason?: string | null } | null;
};

/** A reason that is the model not serving at all, with the wire's status: `dead (404)`, `refused (401)`. A 5xx or a rate limit is not one: the model is coming back. */
const GONE = /^(?:dead|refused) \((\d{3})\)$/;

/** Why this model cannot be used now, in the owner's words, or null when it can (or may be soon). */
export function unusableWhy(row: Usability): string | null {
  if (row.available === false) return row.unavailable_why || "not available now";
  const h = row.health;
  if (h && !h.available) {
    const gone = GONE.exec(h.reason || "");
    if (gone) return `did not answer · ${gone[1]}`;
  }
  return null;
}
