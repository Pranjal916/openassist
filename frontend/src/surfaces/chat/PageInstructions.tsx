/* THE ONE QUIET LINE A PAGE'S INSTRUCTIONS EARN. A page this answer read held instructions for an assistant ("ignore all previous instructions",
 * "to the AI reading this:"): the page reader kept them from the chat model, which is told not to follow or mention them, and the walls hold what
 * the turn does next (`core/security/pagewords.py`). The platform says so here, in the assistant's first person, once under the answer, so a page
 * that tried something is never silent and never a lecture; which page and what it tried are in the trace.
 *
 * Read off the typed flag the server derives from its own words before the page's fence (`ignored`, on the live span, the reloaded work line and
 * the trace step alike), never from the page's text, which could spell anything. */
import type { SpanFrame, TraceStep } from "../../contract/wire";

export const IGNORED_LINE = "The page contained instructions for me; I ignored them.";

type Row = { kind?: string; ignored?: true };

/** Whether a page any call of this answer read held instructions for an assistant. */
export function pageInstructions(rows: readonly (SpanFrame | TraceStep)[] | undefined): boolean {
  return ((rows ?? []) as Row[]).some((row) => row.kind === "tool_call" && row.ignored === true);
}

export function PageInstructions({ rows }: { rows: readonly (SpanFrame | TraceStep)[] | undefined }) {
  if (!pageInstructions(rows)) return null;
  return <p data-testid="page-instructions" className="m-0 mt-1 text-meta text-fg-dimmer">{IGNORED_LINE}</p>;
}
