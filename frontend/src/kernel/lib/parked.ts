/* Every run status that waits on the owner (core/runs/inflight.py PAUSED_STATUSES), and the one test for it: the base status before any `:reason`, so a
   look-alike prefix is not a pause and a surface does not keep a copy of the list that can drift. A PAUSE IS NOT AN ANSWER: `needs_spec` is one, a run held to
   show its plan writes an assistant row carrying it, and the local turn holding the plan card is the only copy that has the plan. */
export const PAUSED = new Set(["needs_approval", "needs_spec", "needs_key", "needs_you"]);

export function isParked(status: string | null | undefined): boolean {
  return PAUSED.has((status || "").split(":", 1)[0] ?? "");
}
