/* `/compact`'s composer-side vocabulary — extracted so the exact-match rule and the reason
 * words are testable without mounting the whole chat surface, the way `merge.ts` and
 * `branches.ts` were pulled out of `Chat.tsx`/`Thread.tsx` for the same reason.
 */

/** The word the composer treats specially. Alone, or followed by whitespace and the owner's words (what to keep), after trimming; `/compactness` and a sentence with the word in
 *  it are ordinary questions and are sent as one. */
export const COMPACT_COMMAND = "/compact";

/** `{ instructions }` for a `/compact` (the words after it, "" for the bare command), or null for text that is no such command. The words are the focus of the one summary
 *  request: they are never sent as a chat message. */
export function compactRequest(text: string): { instructions: string } | null {
  const said = text.trim();
  if (said !== COMPACT_COMMAND && !said.startsWith(`${COMPACT_COMMAND} `) && !said.startsWith(`${COMPACT_COMMAND}\n`) && !said.startsWith(`${COMPACT_COMMAND}\t`)) return null;
  return { instructions: said.slice(COMPACT_COMMAND.length).trim() };
}

/** The reasons `POST .../compact` answers `compacted: false` with, in plain words —
 *  the wire sends a slug, and a reader typed a command and deserves a sentence back. */
const COMPACT_REASON_WORDS: Record<string, string> = {
  "nothing to compact": "Nothing to summarise yet — this conversation is still short.",
  "no summariser": "No summariser is available right now — no local or chat model could be reached.",
  "not-smaller": "The summary did not come out smaller, so nothing changed.",
};

export function compactReasonWords(reason?: string | null, folded?: number | null): string {
  if (reason === "too short") {
    const size = typeof folded === "number" ? ` (about ${folded.toLocaleString("en-US")} tokens to summarise; your own messages stay whole)` : "";
    return `This chat is too short to compact${size}: a summary would not be smaller, so nothing changed.`;
  }
  return (reason && COMPACT_REASON_WORDS[reason])
    || "Nothing changed — the summary was not smaller.";
}
