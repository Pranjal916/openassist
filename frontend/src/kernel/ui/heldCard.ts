/* THE HELD CARD IN THE THREAD IS ONE FRAME: no sheet around it. It is a column a little under half the window, so the owner's own message above it stays in
 * sight, and never under 22rem, which is its head, a floor
 * for its body and its foot), so the verbs in its foot never go under the composer; the card's body is the part that gives. It never shrinks (`shrink-0`): two cards in
 * the sheet make the sheet scroll, and a card the sheet squeezed was a body of 24px with the exact call out of sight. Amber is the ring and the tag, the only amber on it. A decided or flat card (the Approvals
 * page frames its own) wears none of this. On a phone it is half the screen too (it was 62%, and with the sheet's own head it left the thread 0px and
 * pushed the box under the tabs): the sheet is 56%, so the verbs stay in it and the thread keeps a few lines. */
export const HELD_FRAME = "mt-3 flex w-full max-w-[62ch] shrink-0 max-h-[max(46vh,22rem)] max-nav:max-h-[max(50dvh,24rem)] flex-col overflow-hidden rounded-card bg-surface";
export const HELD_RING = { boxShadow: "0 0 0 1.5px var(--signal-solid), var(--elev-2)" } as const;
