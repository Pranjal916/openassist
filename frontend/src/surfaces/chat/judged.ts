/* HOW A HEAVY ANSWER WAS JUDGED: the parent turn ends a judged answer with this exact heading (`core/agent/subagents/heavy.JUDGED_HEAD`), and
 * the page folds what follows it, so the answer reads first and the comparison is one tap away. Only a turn that ran Heavy folds (`ranHeavy`);
 * an answer without the heading is whole. */
import type { SpanFrame, TraceStep } from "../../contract/wire";
import { toolsCalled } from "./ToolCallAsAnswer";

export const JUDGED_HEAD = "## How this was judged";

/** The answer above the heading and the judging under it; `judged` is null when the heading is not a line of its own. */
export function splitJudged(source: string): { answer: string; judged: string | null } {
  const lines = source.split("\n");
  const at = lines.findIndex((line) => line.trim() === JUDGED_HEAD);
  if (at < 0) return { answer: source, judged: null };
  return { answer: lines.slice(0, at).join("\n").trimEnd(), judged: lines.slice(at + 1).join("\n").trim() };
}

/** THE SERVER'S NOTICE OVER AN ANSWER THAT LEANS ON STEPS THAT NEVER RAN OR FAILED (`core/runs/markup.py`, `NOTICE_STEPS`, `NOTICE_SOME`, `NOTICE_SOURCES`). The model
 *  was asked again once; this one is what it still wrote, so the notice reads and the words fold (O2, `docs/specs/browser.md`). */
const UNVERIFIED = ["> These steps did not run;", "> Some steps here did not run;", "> This answer cites tool results that no step returned."];

/** The notice, its own first paragraph, and what the model wrote under it; `notice` is null for any other answer. */
export function splitNoticed(source: string): { notice: string | null; rest: string } {
  if (!UNVERIFIED.some((head) => source.startsWith(head))) return { notice: null, rest: source };
  const at = source.indexOf("\n\n");
  return at < 0 ? { notice: source, rest: "" } : { notice: source.slice(0, at), rest: source.slice(at + 2).trim() };
}

/** Whether a turn ran Heavy: its own rows hold a call to `heavy`, which only a turn the owner flagged Heavy is offered. */
export function ranHeavy(rows: readonly (SpanFrame | TraceStep)[] | undefined): boolean {
  return toolsCalled(rows).has("heavy");
}
