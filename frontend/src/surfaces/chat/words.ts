/* WHO DECIDED A PAUSE, in words: one wording for the step list (`TimelineBody.tsx`) and the
 * inline trace's rows (`traceRows.ts`), so a decision never reads one way on one and another
 * on the other.
 */
import type { RunSource } from "../../contract/wire";
import { pluginName, type Named } from "../../kernel/lib/pluginName";

/** WHO DECIDED, in the owner's words. `decided_by` is `apiv1._decider`'s credential
 *  fingerprint — `session:3f9a1c2e@127.0.0.1` for a signed-in browser, `token:…@…` for the
 *  API bearer — which is the audit record's to keep (the Raw JSON tab still shows it), not a
 *  sentence anyone reads. Either credential is the owner's, so it reads "you", wherever it
 *  came from: the address is not said, since behind a published container port every
 *  request arrives from the bridge's gateway, which is nobody's device. `system`
 *  (the clock, a run moving past the card) names nobody: the closure's own word already says
 *  what closed it. Any other value is shown as the row wrote it. */
export function deciderWords(by: string | null | undefined): string | null {
  if (!by || by === "system") return null;
  return /^(?:session|token):[^@]*@/.test(by) ? "you" : by;
}

/* The words a source wears: where it came from, in the owner's terms, and what the call was about. */

/** Where a source came from, in the owner's words: the plugin by its title, or the tool the assistant itself ran. */
export function sourceHead(source: RunSource, plugins: readonly Named[]): string {
  return source.plugin ? pluginName(source.plugin, plugins) : source.tool;
}

/** What the trace summary says of a call whose arguments it does not read: only their names, "(type)" or "(path, mode)" (`core/inference/toolsummary.py`). A parameter list is not what a call was about. */
const ARGUMENT_NAMES = /^\([\w.-]+(?:, [\w.-]+)*\)$/;

/** What a call was about, or "" when its summary is only a parameter list. */
export const aboutOf = (source: Pick<RunSource, "about">): string => (ARGUMENT_NAMES.test(source.about) ? "" : source.about);

/** The line a source wears in the row: where it came from, then what the call was about (else the tool's name). */
export function sourceLine(source: RunSource, plugins: readonly Named[]): string {
  const about = aboutOf(source) || (source.plugin ? source.tool : "");
  return about ? `${sourceHead(source, plugins)} · ${about}` : sourceHead(source, plugins);
}
