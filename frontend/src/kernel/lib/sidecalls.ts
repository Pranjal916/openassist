/* A SIDE CALL IS NAMED FOR WHAT IT DID, never as the chat. The safety check, the page reader, a notes lookup and the
 * other jobs the platform runs on its own model are model calls in a turn's trace like the chat model's; drawn by the model's name alone, a
 * small local model's row read as "the chat ran on it". So every surface that names a model call asks here first: a side call gets its job
 * as the label and the model second, and the chat model's own calls keep the model as the label. */

/** The job of each metering purpose (`core/security/metered.PURPOSES`), as a short noun. A purpose not listed falls back to the server's words. */
const SIDE_LABELS: Record<string, string> = {
  critic: "safety check",
  reader: "page reader",
  recall: "notes lookup",
  compaction: "summary of earlier turns",
  sessions: "conversation title",
  judge: "answer check",
  presenter: "write-up",
};

/** The job a model call did for the platform, or null when it is the chat model's own call. */
export function sideCallLabel(step: { overhead?: boolean; purpose?: string | null; says?: string | null }): string | null {
  if (!step.overhead && step.purpose !== "reader") return null;
  return (step.purpose && SIDE_LABELS[step.purpose]) || step.says || step.purpose || "side call";
}

/* WHERE THE OWNER CHANGES IT. A side call's row names the
 * model it ran on and, one tap away, the Models page row of the job, so the owner never has to guess which lever chose it. A job is a role the owner
 * points at any model, never a place: the link says where to change it, not what to change it to. */
const SIDE_ROWS: Record<string, string> = {
  reader: "page-reader",
  critic: "safety-check",
  compaction: "other-jobs",
};

/** The Models page's row for the job a side call did (`/models#<section>`), and the words of the link to it; null for the chat model's own call. */
export function sideCallSetting(step: { overhead?: boolean; purpose?: string | null; says?: string | null }): { to: string; words: string } | null {
  if (!sideCallLabel(step)) return null;
  return { to: `/models#${(step.purpose && SIDE_ROWS[step.purpose]) || "side-jobs"}`, words: "Change in Settings › Models" };
}
