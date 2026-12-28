/* Where a conversation forked, and which fork you are looking at.
 *
 * PURE, and separated out for that reason alone. Every question this file answers is
 * arithmetic over `parent_id` — the shape the server already sends — and none of it needs
 * a component, a runtime or a render pass to be true. The transcript that consumed it used
 * to be somebody else's, and the same answers had to be reconstructed from that library's
 * own message projection; extracting them means the maths survives the renderer rather
 * than being one more thing the renderer knows.
 *
 * `tree` arrives ONLY when a conversation has actually forked — the overwhelmingly common
 * case is a flat list, and every function here degrades to "one of one" against it rather
 * than pretending a picker is needed.
 */
import type { Message } from "../../kernel/lib/turntypes";

/** The versions of one question: every message sharing its parent, oldest first.
 *
 *  Ordered by `seq` rather than by `id`, because `seq` is what the server allocates inside
 *  the insert's own transaction and is therefore the order things were actually said.
 *  A single-element result is the answer for the flat case and is not special-cased.
 */
export function siblingsOf(tree: Message[] | undefined, message: Message): Message[] {
  if (!tree || tree.length === 0) return [message];
  const kin = tree.filter(
    (m) => m.role === message.role && (m.parent_id ?? null) === (message.parent_id ?? null));
  if (kin.length <= 1) return [message];
  return [...kin].sort((a, b) => a.seq - b.seq);
}

/** The deepest message under this one — what `head_id` has to be set to.
 *
 *  A BRANCH IS CHOSEN BY ITS TIP, not by its fork point. Setting the head to the sibling
 *  itself would show the question and hide every answer under it, which renders as a
 *  conversation that lost its replies. Walking down means: at each level take the LAST
 *  child by `seq`, which is the version most recently said on that path.
 *
 *  Cycle-guarded. `parent_id` is a foreign key into the same table and nothing in the
 *  schema forbids a loop; a malformed row should render a short conversation, never hang
 *  the tab that opened it.
 */
export function tipOf(tree: Message[] | undefined, from: Message): number {
  if (!tree || tree.length === 0) return from.id;
  const children = new Map<number, Message[]>();
  for (const m of tree) {
    const parent = m.parent_id ?? null;
    if (parent === null) continue;
    const kin = children.get(parent);
    if (kin) kin.push(m); else children.set(parent, [m]);
  }
  const seen = new Set<number>([from.id]);
  let at = from;
  for (;;) {
    const kin = children.get(at.id);
    if (!kin || kin.length === 0) return at.id;
    const next = [...kin].sort((a, b) => a.seq - b.seq).at(-1);
    if (!next || seen.has(next.id)) return at.id;
    seen.add(next.id);
    at = next;
  }
}

/** Every message on the branch ending at `headId` — the conversation you are looking at.
 *
 *  WALKED FROM THE DURABLE COLUMNS, not from the list the transcript happens to be handed.
 *  The host already drops served rows that a live turn is drawing, so that list goes EMPTY
 *  exactly when every visible message belongs to a turn — and a branch rule reading it then
 *  concludes there is no branch and shows the turns from both. Walking `parent_id` up from
 *  `head_id` cannot be fooled that way: it is the same two columns the server used to pick
 *  what to send.
 *
 *  Empty when there is no tree or no head, which callers read as "everything is current" —
 *  the flat case, where there is exactly one branch and nothing to be off.
 */
export function pathTo(tree: Message[] | undefined,
                       headId: number | null | undefined): Set<number> {
  const path = new Set<number>();
  if (!tree || tree.length === 0 || !headId) return path;
  const byId = new Map(tree.map((m) => [m.id, m]));
  let at = byId.get(headId);
  while (at && !path.has(at.id)) {           // `has` also guards a malformed parent cycle
    path.add(at.id);
    at = at.parent_id ? byId.get(at.parent_id) : undefined;
  }
  return path;
}

/** The question an answer is an answer to, so "ask this again" knows what to re-send.
 *
 *  An assistant message has no independent existence to fork from — the server refuses an
 *  assistant id outright — so a regenerate is always a re-send of the QUESTION with
 *  `replaces` pointing at it. Walks the visible list backwards rather than the tree,
 *  because the thing being regenerated is the thing on screen.
 */
export function questionAbove(messages: Message[], answerId: number): Message | null {
  const at = messages.findIndex((m) => m.id === answerId);
  if (at < 0) return null;
  for (let i = at - 1; i >= 0; i -= 1) {
    const earlier = messages[i];
    // A follow-up turn's question is the system's line (`core/subagents/followup.py`): nothing re-sends it as the owner's words.
    if (earlier && earlier.role === "user") return earlier.kind === "followup" ? null : earlier;
  }
  return null;
}

/** The versions of an ANSWER: the question's siblings that say the same words, oldest first. Asking again sends the question
 *  with the same words, so each regeneration is one more of them; an edit changes the words and is a version of the QUESTION
 *  (`editsOf`) instead. A question nobody re-asked has one. */
export function rerunsOf(tree: Message[] | undefined, question: Message): Message[] {
  const same = (m: Message) => m.content.trim() === question.content.trim();
  const kin = siblingsOf(tree, question).filter(same);
  return kin.length ? kin : [question];
}

/** The versions of a QUESTION as the owner worded it: one per distinct wording, represented by the latest sibling that says it
 *  (the one whose branch was most recently walked), oldest wording first. A question that was only ever re-asked has one. */
export function editsOf(tree: Message[] | undefined, question: Message): Message[] {
  const latest = new Map<string, Message>();
  for (const m of siblingsOf(tree, question)) latest.set(m.content.trim(), m);
  return [...latest.values()].sort((a, b) => a.seq - b.seq);
}

/** Where a question stands among its wordings, `{ at, of }`, or null when it has only one: the pager under the question. */
export function wordingOf(tree: Message[] | undefined, question: Message): { at: number; of: number } | null {
  const kin = editsOf(tree, question);
  if (kin.length <= 1) return null;
  const at = kin.findIndex((m) => m.content.trim() === question.content.trim());
  return at < 0 ? null : { at: at + 1, of: kin.length };
}
