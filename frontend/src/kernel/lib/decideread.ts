/* A DECIDE WHOSE ANSWER NEVER CAME. The tap may have landed: the server records a decision and answers once the run's leg is taken up
 * (`core/api/v1/approvals.py`, `_carried_on`), so an answer that is lost on the way back (the browser's 20 s ran out, the connection
 * dropped, a proxy gave up) says nothing about the card. Offering the verbs again would invite a second decision on a card that has one,
 * so the card is read back first (`GET /approvals/{id}`) and the verbs return only when the server says it is still waiting. The server
 * never records a card twice (`approvals.decide` moves a pending row only), so this is about what the owner is told, not about safety.
 *
 * Only the answers that carry no word from the server count as lost: no response at all (`ApiError` 0), a gateway's 5xx, and fetch's own
 * network failure. A 4xx is the server speaking, and a plain `Error` is a caller's own. */
import { api, ApiError } from "./api";
import type { Approval } from "./approvaltypes";

/** How many times the card is read, and how long between reads: the first read follows the lost answer at once. */
export const READBACK_TRIES = 3;
export const READBACK_GAP_MS = 1500;

/** Whether this failure is an answer that never came, as opposed to one the server gave. */
export function answerLost(error: unknown): error is Error {
  if (error instanceof ApiError) return error.status === 0 || error.status >= 500;
  return error instanceof TypeError;
}

/** What the server says became of a tap: `decided` with the row it recorded, `pending` when nothing was recorded, `unknown` when the card
 *  could not be read (or is gone). `pending` is said only when two reads, a gap apart, both found the card waiting: a tap that was still on its
 *  way to the row when the first read was made is not "nothing was recorded". */
export type Landed = { kind: "decided"; row: Approval } | { kind: "pending" } | { kind: "unknown" };

export async function readBack(id: number): Promise<Landed> {
  let waiting = false;
  for (let attempt = 0; attempt < READBACK_TRIES; attempt += 1) {
    if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, READBACK_GAP_MS));
    try {
      const row = await api<Approval>(`/approvals/${id}`);
      if (row.decided_at) return { kind: "decided", row };
      if (waiting) return { kind: "pending" };
      waiting = true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) return { kind: "unknown" };
    }
  }
  return { kind: "unknown" };
}
