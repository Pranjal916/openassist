/* THE WORDS FOR A BACKGROUND TASK, in one place for everything that draws one — the Watch tree
 * and its detail panel, the trace's task rows, the browser notice — so a task cannot read
 * "waiting for you" in one place and `needs_approval` in another.
 *
 * The statuses are the run's own (`runs.status`); a subagent has no vocabulary of its own. The
 * tone is `kernel/ui/kit`'s four-hue rule: amber only for the one state that needs the owner,
 * red for a task that ended without its answer, and no colour for the ordinary rest. A stop the
 * owner asked for is ordinary: drawn red, every Stop all read as a row of failures.
 */
import type { Tone } from "../../kernel/ui/kit";

const WORDS: Record<string, readonly [string, Tone]> = {
  queued: ["queued", "neutral"],
  running: ["working", "neutral"],
  needs_approval: ["waiting for you", "signal"],
  needs_spec: ["waiting for you", "signal"],
  ok: ["done", "neutral"],
  error: ["failed", "stop"],
  budget_exceeded: ["stopped at its budget", "stop"],
  cancelled: ["stopped", "neutral"],
  abandoned: ["lost in a restart", "stop"],
  denied: ["refused", "stop"],
};

export function statusWords(status: string | null | undefined): string {
  const known = WORDS[status || ""];
  return known ? known[0] : (status || "unknown").replace(/_/g, " ");
}

export function statusTone(status: string | null | undefined): Tone {
  return WORDS[status || ""]?.[1] ?? "neutral";
}

/** Still going: its steps can still grow, so it is worth following live. */
export function isLive(status: string | null | undefined): boolean {
  return status === "queued" || status === "running";
}

/** Parked on a card: the statuses a row asks the owner with. */
export function isPaused(status: string | null | undefined): boolean {
  return status === "needs_approval" || status === "needs_spec";
}

/** Not over: going, or parked on a card — what `POST /runs/{id}/cancel` can still stop. */
export function isOpen(status: string | null | undefined): boolean {
  return isLive(status) || isPaused(status);
}

/** A report row's header, read back off the text `core/subagents/delivery.py`'s `report_text` wrote: `Background · <title> · <status>`. The title may itself
 *  hold ` · `, so the status is what follows the LAST one. A row that does not start with the header (the one-line "was lost when the assistant restarted")
 *  names neither. */
export type ReportParts = { title: string | null; status: string | null };

const HEAD = "Background · ";

export function reportParts(content: string | null | undefined): ReportParts {
  const text = content || "";
  const cut = text.indexOf("\n");
  const first = cut < 0 ? text : text.slice(0, cut);
  if (!first.startsWith(HEAD)) return { title: null, status: null };
  const rest = first.slice(HEAD.length);
  const at = rest.lastIndexOf(" · ");
  if (at < 0) return { title: rest.trim() || null, status: null };
  return { title: rest.slice(0, at).trim() || null, status: rest.slice(at + 3).trim() || null };
}
