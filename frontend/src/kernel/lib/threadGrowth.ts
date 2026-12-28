/* GROWTH A PINNED THREAD SHOULD FOLLOW, said by the thing that grew. A thread that follows new content (`surfaces/chat/scrollAnchor.ts`)
 * cannot see height that arrives after its own commit: a lazy chart replacing its code-block fallback, a Sources row under a cited
 * answer, the decision lines a reload fetches. Each announces itself with this event, dispatched bubbling from inside the column, and a
 * thread whose reader is pinned to the bottom follows it. Growth the reader caused (a receipt or Steps block they opened) announces
 * nothing, so a tap never carries them past the control they used. Lives in the kernel because the kernel's own blocks announce. */
export const THREAD_GREW = "oa:thread-grew";

/** Tell the thread this element's height was just added at its end. A no-op outside a thread: the event bubbles to nothing. */
export function announceGrowth(from: Element | null | undefined): void {
  from?.dispatchEvent(new CustomEvent(THREAD_GREW, { bubbles: true }));
}
