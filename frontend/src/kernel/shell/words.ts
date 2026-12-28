/* What a private-data card says in words, and the one test for whether a row is drawn as one (`privateOf`): the prototype's `leakCard`. */
import type { PrivateBlock, Approval } from "../../contract/wire";

/** The card's title: the prototype's. */
export const PRIVATE_TITLE = "Private data is leaving";
/** Under the verbs: a private-data card has no `Always`, however often it is asked. */
export const NEVER_ALWAYS = "Private data never gets “Always”.";

/** THE PROMISE, in the words it is made in wherever the owner reads about the check on what a chat read (docs/specs/read-leak.md, the promise at the top): a card means the
 *  model pasted the owner's words, and it sees only pasted words, so something can leave without a card. The same sentence is on Settings' row and the rule's plain words (`core/security/rulewords.py`),
 *  and `tests/private-promise.test.ts` holds every place against a word that claims more. */
export const PROMISE = "A card means the model pasted your words. The check sees only pasted words, so something can leave without a card.";
/** Under What leaves, on a card for words a read returned: the prototype's own sentence for what a card of this kind is. */
export const READ_PROMISE = "The agent pasted your words. The check sees only pasted words, so something can leave without a card.";
/** The gap card's title and its sentence: nothing in the call matched, but this chat can no longer vouch for what it read. */
export const GAP_TITLE = "This chat can no longer check what it read";
export const GAP_WORDS = "This chat can no longer check everything it read, so this search waits for you. Start clean clears it.";
/** What the middle verb of a read card lets through, in the owner's words: that read, that host, the rest of this turn. */
export const readReach = (host: string): string => `Anything from this read may go to ${host || "that host"} for the rest of this turn.`;

type Match = NonNullable<PrivateBlock["match"]>;
const matchOf = (block: PrivateBlock | null | undefined): Match | null => block?.match ?? null;
/** The block is about words a read returned. */
export const isReadMatch = (block: PrivateBlock | null | undefined): boolean => matchOf(block)?.class === "read";
/** The block is the gap card's: Allow once and Deny, nothing wider. */
export const isGapMatch = (block: PrivateBlock | null | undefined): boolean => matchOf(block)?.class === "unchecked";

/** The card's title: the prototype's, except for the gap card, which is not about private data leaving but about a chat that cannot check. */
export const privateTitle = (row: Approval): string => (isGapMatch(row.preview?.private) ? GAP_TITLE : PRIVATE_TITLE);

/** Whether the server holds this row as a private-data card (`approval_kind`: the rule decides, never the tool column). It gets the prototype's
 *  words and no `Always` whether or not the guard's tag covers its block. */
export const isPrivate = (row: Approval): boolean => row.kind === "private_data" || row.rule === "private-data";

/** The block a private-data card draws, or null for any other card and for a private-data card whose block the guard's tag does not cover: that
 *  card is drawn as the plain one it falls back to, under the words that say it can only be denied. */
export function privateOf(row: Approval): PrivateBlock | null {
  if (row.kind === "private_data") return row.preview?.private ?? null;
  // A plugin write's own pause (the hold, E2's card, rule 8's) wears the read it carries: it keeps its title and its verbs and gains From, To and What leaves.
  const block = row.preview?.private ?? null;
  return isReadMatch(block) ? block : null;
}

/** The critic's line under a held call, or nothing: `concur` and `challenge` (with its reason)
 *  and `unavailable` are opinions or the lack of one; `unreviewed` and no verdict draw no line,
 *  so a card nobody judged never reads as a concurrence. The one wording of it, for the card and for the trace.
 *  No tail saying it cannot approve: the line is labelled as the reviewer's, and the card's verbs are the owner's alone. */
/** The reason a card carries when the reviewer is skipped by design (`core/security/critic.NOT_A_READ`, a read): not a reviewer that failed to answer, so no line. */
const SKIPPED = "not reviewed:";
/** Whether the reviewer was skipped for this card by design rather than asked and silent. */
export const reviewerSkipped = (card: Pick<Approval, "critic_verdict" | "critic_reason"> | undefined): boolean =>
  card?.critic_verdict === "unavailable" && (card.critic_reason ?? "").startsWith(SKIPPED);
/** THE MODEL THAT REVIEWED IS NAMED when the row recorded it (`approvals.critic_model`): the owner picks the reviewer, and a line
 *  that hid which model spoke could not show a pick being ignored. Its provider prefix is dropped, as every model line drops it. */
export function criticWords(card: Pick<Approval, "critic_verdict" | "critic_reason"> & { critic_model?: string | null } | undefined): string | undefined {
  if (reviewerSkipped(card)) return undefined;
  const verdict = card?.critic_verdict;
  const model = (card?.critic_model || "").split("/").pop();
  const by = model ? ` (${model})` : "";
  if (verdict === "concur") return `concur · the action matches its rule${by}`;
  if (verdict === "challenge") return `challenge${card?.critic_reason ? ` · ${card.critic_reason}` : ""}${by}`;
  if (verdict === "unavailable") return `the second check didn't answer${by}`;
  return undefined;
}

/** WHETHER A CARD SAYS ANYTHING OF THE REVIEWER: never on a read that stays on this machine (the reviewer is skipped there by design), and "didn't
 *  answer" only on a card that changes or sends something. A read whose address leaves this machine keeps an objection: that is what it is for. */
export function reviewerShown(card: Pick<Approval, "critic_verdict" | "critic_reason" | "effect" | "tool" | "risk">): boolean {
  if (reviewerSkipped(card)) return false;
  if ((card.effect === "read" || READS.has(card.tool ?? "")) && card.risk !== "leaves-box") return false;
  return card.critic_verdict !== "unavailable" || card.effect === "write" || card.effect === "send" || !card.effect;
}

/** The built-in tools that only read. */
const READS = new Set(["web_fetch", "memory_read", "memory_search", "WebFetch", "Read", "Grep", "Glob"]);

/** The deny verb's words on every card: the thread's, the Approvals page's, the strip's chip and an email's. "Don't allow", as a person says it:
 * the verb, its key (N) and what it does are Deny's. */
export const DENY_LABEL = "Don't allow";
