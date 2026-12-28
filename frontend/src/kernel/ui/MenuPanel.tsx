/* The kebab's panel: where it lands, how it is driven, and how it goes away.
 *
 * Split from `Menu.tsx` so the measuring, the portal and the key handling are a chunk nobody
 * downloads until they press a kebab. See `Menu.tsx`'s header for why that matters here.
 *
 * A default export, because `lazy()` takes a module whose default is the component.
 */
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";

import type { MenuItem } from "./Menu";

/** How far the panel sits from the trigger, and how close it may come to the window edge. */
const GAP = 4;
const EDGE = 8;

/** Roughly what one item costs, used only to decide which side to open on before the panel
 *  has been laid out. The real height is measured on the frame after. */
const ITEM_H = 30;

export default function MenuPanel({ anchor, items, label, onClose }: {
  anchor: RefObject<HTMLElement | null>;
  items: MenuItem[];
  label: string;
  onClose: (restoreFocus: boolean) => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);

  /* Where it goes, measured from the trigger's own box in viewport coordinates, because that
     is what `position: fixed` reads. Right-aligned to the trigger: the kebab sits at the right
     edge of a row, so a left-aligned panel would hang off the pane. Flipped above when there
     is not room below.

     `useLayoutEffect` rather than `useEffect`: it runs between render and paint, so the panel
     is never painted at the top-left corner of the window for one frame first. */
  useLayoutEffect(() => {
    const box = anchor.current?.getBoundingClientRect();
    if (!box) return;
    const height = panel.current?.offsetHeight || items.length * ITEM_H;
    const width = panel.current?.offsetWidth || 160;
    const below = box.bottom + GAP;
    const above = box.top - GAP - height;
    const fitsBelow = below + height <= window.innerHeight - EDGE;
    setAt({
      left: Math.max(EDGE, Math.min(box.right - width, window.innerWidth - width - EDGE)),
      top: fitsBelow ? below : Math.max(EDGE, above),
    });
  }, [anchor, items.length]);

  /* The first item takes focus, so the keyboard path starts where the pointer path does.
     Without it Tab walks out of the menu into whatever the portal sits next to in the DOM,
     which is the body, not the row. */
  useEffect(() => {
    panel.current?.querySelector<HTMLButtonElement>("button")?.focus();
  }, []);

  /* Three ways out. A click elsewhere and Escape are the obvious pair; scroll is the third,
     because this panel is positioned once against a box that can move under it, and a menu
     that stays put while its own row scrolls away points at the wrong row. Closing is honest
     and cheap; re-measuring every frame is neither.

     `pointerdown` rather than `click`, so the menu is gone before the thing underneath
     reacts: a click handler would let one gesture both dismiss the menu and press whatever
     was behind it. `capture` on scroll, because scroll does not bubble. */
  useEffect(() => {
    // The box at open, so a scroll can be judged against what it must mean: the trigger moving
    // under a panel that stays put. Any other scroll in the capture path, such as a sibling
    // pane settling after a fetch, must not close the menu.
    const openBox = anchor.current?.getBoundingClientRect() ?? null;
    const away = (event: PointerEvent) => {
      const target = event.target as Node;
      if (panel.current?.contains(target) || anchor.current?.contains(target)) return;
      onClose(false);
    };
    /* Except the panel's own scroll: the panel has a height ceiling and scrolls inside it, and
       a capture-phase listener sees that scroll too, so reaching for an item at the bottom
       would close the menu. The event's target says which scroll this is. */
    const gone = (event: Event) => {
      if (event.target instanceof Node && panel.current?.contains(event.target)) return;
      // And except a scroll that did not move the trigger. `resize` still closes
      // unconditionally: the panel's position is keyed to a window size that just changed.
      if (event.type === "scroll") {
        const now = anchor.current?.getBoundingClientRect();
        if (now && openBox
            && Math.abs(now.top - openBox.top) < 1 && Math.abs(now.left - openBox.left) < 1) {
          return;
        }
      }
      onClose(false);
    };
    document.addEventListener("pointerdown", away);
    window.addEventListener("scroll", gone, true);
    window.addEventListener("resize", gone);
    return () => {
      document.removeEventListener("pointerdown", away);
      window.removeEventListener("scroll", gone, true);
      window.removeEventListener("resize", gone);
    };
  }, [anchor, onClose]);

  const step = (delta: number) => {
    const buttons = Array.from(
      panel.current?.querySelectorAll<HTMLButtonElement>("button") ?? []);
    if (!buttons.length) return;
    const here = buttons.findIndex((one) => one === document.activeElement);
    // Wraps at both ends: Down at the bottom doing nothing feels broken in a menu this short.
    const next = (here + delta + buttons.length) % buttons.length;
    buttons[next]?.focus();
  };

  return createPortal(
    <div ref={panel} role="menu" aria-label={label}
      /* `visibility` rather than a conditional render: the panel has to be in the document to
         be measured, and a menu that renders nothing on its first frame cannot report its own
         height to the code deciding which side of the trigger to open on. */
      style={{ position: "fixed", left: at?.left ?? 0, top: at?.top ?? 0,
               visibility: at ? "visible" : "hidden" }}
      onKeyDown={(event) => {
        if (event.key === "Escape") { event.stopPropagation(); onClose(true); }
        else if (event.key === "ArrowDown") { event.preventDefault(); step(1); }
        else if (event.key === "ArrowUp") { event.preventDefault(); step(-1); }
        /* Tab closes rather than being trapped: a menu is not a dialog, and tabbing out of one
           is a legitimate way to leave it.

           Focus goes back to the trigger first, synchronously, before the browser acts on the
           key. Otherwise the panel unmounts from under the focused element and the browser
           resumes tabbing from `document.body`, dropping the reader at the top of the page. */
        else if (event.key === "Tab") onClose(true);
      }}
      /* A height ceiling and a scroll, so a long list cannot run off the bottom of the screen
         with its last item unreachable. */
      className="z-50 min-w-[9rem] max-h-[60vh] overflow-y-auto card p-1 flex flex-col
                 shadow-lg">
      {items.map((item) => (
        <button key={item.key} type="button" role="menuitem"
          onClick={() => {
            item.onSelect();
            if (!item.keepOpen) onClose(true);
          }}
          className={`text-left font-mono text-[0.7rem] px-2 py-1.5 rounded-sm
                      cursor-pointer bg-transparent border-0
                      focus-visible:outline focus-visible:outline-2
                      focus-visible:outline-line-hi
                      ${item.tone === "danger"
                        ? "text-stop hover:bg-stop/10"
                        : "text-fg-dim hover:text-fg hover:bg-surface-2"}`}>
          {item.label}
        </button>
      ))}
    </div>,
    document.body);
}
