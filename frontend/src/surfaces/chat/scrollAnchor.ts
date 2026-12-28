/* Scroll anchoring for the thread.
 *
 * WHEN CONTENT ABOVE THE READER CHANGES HEIGHT — a thought expanded, a finished turn's
 * timeline folding shut, a row re-measured as it scrolls into range — the text under the
 * reader's eyes must not move. The browser's native `overflow-anchor` covers the simple
 * cases, but a React commit can replace the anchor node itself out from under it, so the
 * thread tracks its own anchor: the first row intersecting the viewport top, and that
 * row's distance from the top of the scroll content. After each commit the anchor's
 * shift is added back to scrollTop, putting the same text back under the same pixels.
 *
 * WHILE PINNED the hook does nothing but re-snapshot: the follow effect owns the bottom,
 * and two writers on one scroll position is how a reader ends up somewhere they never
 * asked to be.
 *
 * ONE WRITER, SO THE BOX TURNS THE BROWSER'S ANCHORING OFF (`overflow-anchor: none` on it, in `Thread.tsx`). Left on, the browser
 * has already moved a reader whose content grew above them by the time the observer below runs, and `hold` would add the same
 * shift again (a 90 px growth moved the reader 180 px).
 *
 * GROWTH NO COMMIT OF THE THREAD ANNOUNCED has two halves. A ResizeObserver on the column runs `hold` for any resize, so a row
 * that grows above an unpinned reader (a Sources row arriving after its own fetch, a trace loading) puts the anchor back. It does
 * NOT follow the bottom: most growth is the reader's own (a Steps block or a receipt opened by a tap), and following it would
 * snap a pinned reader past the control they just used. Growth the reader did not cause and that belongs at the bottom is
 * ANNOUNCED instead, by a `THREAD_GREW` event dispatched from inside the column (`Cited.tsx`), and a pinned thread follows that.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, type RefObject } from "react";

import { THREAD_GREW } from "../../kernel/lib/threadGrowth";

/* Re-exported: the event is the kernel's (its own blocks announce), and the thread is who listens. */
export { THREAD_GREW };

/** The blocks a reader reads by: the finer anchor inside a row. */
const READ_BLOCKS = "p, li, pre, blockquote, h1, h2, h3, h4, table, [data-testid=steer]";

/** A row's top relative to the scroll box's content, walking the offsetParent chain. */
function contentTop(el: HTMLElement, box: HTMLElement): number {
  let top = 0;
  let node: HTMLElement | null = el;
  while (node && node !== box) {
    top += node.offsetTop;
    node = node.offsetParent as HTMLElement | null;
  }
  return top;
}

/** Track rows and hold the reader's place. Returns the ref callback for a row wrapper;
 *  call it with the row's stable key (`m{id}` / `t{key}`, the same keys the list uses). */
export function useScrollAnchor(boxRef: RefObject<HTMLDivElement | null>,
                                /** Whether the thread follows the bottom NOW (`stickToBottom.ts`): a ref, so a gesture that let go a moment ago is already seen. */
                                pinned: RefObject<boolean>,
                                /** Told after the column resizes and the place is held, with the box. */
                                onResize?: (box: HTMLElement) => void,
                                /** Told after this hook wrote scrollTop, so the scroll event that write causes is not taken for the reader. */
                                wrote?: (box: HTMLElement) => void) {
  const rows = useRef(new Map<string, HTMLElement>());
  const wroteNow = useRef(wrote);
  wroteNow.current = wrote;
  const anchor = useRef<{ key: string; top: number; inner: HTMLElement | null; innerTop: number } | null>(null);

  /* The outer useCallback keeps ONE function identity; the per-key closure it returns is
     cheap to rebuild, and a ref that detaches and re-attaches the same element is a map
     delete plus a map set — nothing the browser has to lay out again. */
  const registerRow = useCallback(
    (key: string) => (el: HTMLDivElement | null) => {
      if (el) rows.current.set(key, el);
      else rows.current.delete(key);
    },
    []);

  /* THE ANCHOR IS THE LINE BEING READ, not only its row: one turn is one row, and a line inside it that comes or goes above the reader (a
     status line, a steps line, a block folding) moves the words without moving the row's top. Inside a row that starts above the viewport,
     the first block that reaches into the viewport is the anchor; the row is the fallback when that block is gone. */
  const snapshot = useCallback((box: HTMLElement) => {
    const at = box.scrollTop;
    for (const [key, el] of rows.current) {
      const top = contentTop(el, box);
      if (top + el.offsetHeight > at) {
        let inner: HTMLElement | null = null;
        let innerTop = 0;
        if (top < at) {
          for (const node of el.querySelectorAll<HTMLElement>(READ_BLOCKS)) {
            const nodeTop = contentTop(node, box);
            if (nodeTop + node.offsetHeight > at) { inner = node; innerTop = nodeTop; break; }
          }
        }
        anchor.current = { key, top, inner, innerTop };
        return;
      }
    }
    anchor.current = null;
  }, []);

  /* Put the anchor row back where it was, then take the next snapshot. Not while pinned. */
  const hold = useCallback((box: HTMLElement, pinnedNow: boolean) => {
    if (!pinnedNow) {
      const prev = anchor.current;
      const el = prev ? rows.current.get(prev.key) : undefined;
      if (prev && el) {
        const shift = prev.inner?.isConnected ? contentTop(prev.inner, box) - prev.innerTop : contentTop(el, box) - prev.top;
        /* Sub-pixel shifts are layout noise, not a jump — writing scrollTop for them
           would fight the browser's own anchoring on every frame. */
        if (Math.abs(shift) >= 1) {
          box.scrollTop += shift;
          wroteNow.current?.(box);
        }
      }
    }
    /* A row the list dropped (a branch switch, a replaced turn) leaves no anchor behind:
       the next snapshot simply picks whatever is at the viewport top now. */
    snapshot(box);
  }, [snapshot]);

  /* No dependency array: any commit may have changed a row's height, and the correction
     has to land before paint or the reader sees the jump this exists to prevent. */
  useLayoutEffect(() => {
    const box = boxRef.current;
    if (box) hold(box, Boolean(pinned.current));
  });

  /* Growth without a commit of the thread: held in place by the observer, followed only when a row announces it. */
  const pinnedNow = pinned;
  const onResizeNow = useRef(onResize);
  onResizeNow.current = onResize;
  useEffect(() => {
    const box = boxRef.current;
    const column = box?.firstElementChild;
    if (!box || !column) return;
    const announced = () => {
      if (!pinnedNow.current) return;
      box.scrollTop = box.scrollHeight;
      wroteNow.current?.(box);
    };
    box.addEventListener(THREAD_GREW, announced);
    if (typeof ResizeObserver === "undefined") return () => box.removeEventListener(THREAD_GREW, announced);
    const watch = new ResizeObserver(() => { hold(box, Boolean(pinnedNow.current)); onResizeNow.current?.(box); });
    watch.observe(column);
    return () => { watch.disconnect(); box.removeEventListener(THREAD_GREW, announced); };
  }, [boxRef, hold, pinnedNow]);

  return registerRow;
}
