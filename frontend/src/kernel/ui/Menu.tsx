/* The kebab: a row's verbs, put away until you reach for them. `.row-actions` hides row
 * actions until hover or focus, but invisible words still take their room;
 * one glyph does not.
 *
 * The panel is lazy and portaled, and both are load-bearing:
 *
 *   * **Lazy**, because this trigger is on the first-paint path (the conversation list) and
 *     the panel is measurement, focus management and an escape hatch nobody needs until they
 *     press the button. The rule the `Sheet` header states applies in reverse here: the
 *     trigger may be eager, the panel may not.
 *   * **Portaled**, because the row it hangs off lives inside a pane that scrolls
 *     (`overflow-y-auto`), and an absolutely positioned menu inside that box is clipped by
 *     it. Portaling costs the position calculation the panel does and buys a menu that is
 *     never trimmed by its own list.
 *
 * Not a dialog. The `Sheet` rule that a modal is that one component is about modals: things
 * that take the screen, trap focus and have to be dismissed. A menu closes on the next click
 * anywhere and never blocks what is behind it, so a turn still streaming behind the row keeps
 * streaming.
 */
import { Suspense, lazy, useCallback, useRef, useState, type ReactNode } from "react";

export type MenuItem = {
  key: string;
  /** What the row says. A node rather than a string so an item can name what it is about to
   *  do to something — `delete "my notes"?` — without this component learning about titles. */
  label: ReactNode;
  onSelect: () => void;
  /** Destructive. One per menu is the expectation; the tone is the only thing that carries
   *  it, because a confirm step is the caller's to build (see `keepOpen`). */
  tone?: "danger";
  /** Leave the menu open after this item is chosen.
   *
   *  For the two-tap delete, which this product prefers to a `confirm()` dialog: the second
   *  tap names what it is about to delete, and nothing freezes while you read it. Closing on
   *  the first tap would turn a two-tap confirmation into a two-journey one. */
  keepOpen?: boolean;
};

const MenuPanel = lazy(() => import("./MenuPanel"));

export function Menu({ label, items, onOpenChange }: {
  /** The accessible name of the trigger — "actions for my notes". Never just "actions": a
   *  screen reader walking fifty rows would hear the same word fifty times. */
  label: string;
  items: MenuItem[];
  /** Told when the menu opens and closes, for a caller that has state to reset.
   *
   *  Reset on both edges, not only on close: this component can be unmounted while its menu
   *  is open (the row it hangs off is re-rendered away by a refetch), and an unmount is not a
   *  close, so nothing fires. A two-tap delete armed at that moment stays armed, and the next
   *  menu opened on that row is one tap from deleting something the reader never confirmed.
   *  Resetting when the menu opens makes a freshly opened menu unarmed by construction. */
  onOpenChange?: (open: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);

  const change = useCallback((next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  }, [onOpenChange]);

  /** Closing returns focus to the trigger, except when the reason it closed was a click
   *  somewhere else: moving focus back under someone who just clicked elsewhere is the menu
   *  arguing with them. */
  const close = useCallback((restore: boolean) => {
    change(false);
    if (restore) trigger.current?.focus();
  }, [change]);

  return (
    <>
      <button ref={trigger} type="button"
        aria-haspopup="menu" aria-expanded={open} aria-label={label} title={label}
        onClick={() => change(!open)}
        className="shrink-0 px-1 py-0.5 rounded-sm text-fg-dimmer hover:text-fg
                   hover:bg-surface-2 cursor-pointer bg-transparent border-0
                   focus-visible:outline focus-visible:outline-2 focus-visible:outline-line-hi">
        {/* A glyph rather than an icon: the icon set has no kebab, and one character that every
            font in the stack draws the same way is cheaper than one more mark to maintain. */}
        <span aria-hidden="true" className="font-mono text-sm leading-none">⋮</span>
      </button>
      {/* No fallback: a flash of skeleton where a menu should be reads as a bug, and a slow
          chunk just means the menu appears when it arrives. */}
      {open ? (
        <Suspense fallback={null}>
          <MenuPanel anchor={trigger} items={items} label={label} onClose={close} />
        </Suspense>
      ) : null}
    </>
  );
}
