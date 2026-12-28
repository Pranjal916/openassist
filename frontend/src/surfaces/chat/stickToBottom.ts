/* STICK TO THE BOTTOM ONLY WHILE THE READER IS THERE: the thread's follow, and how a reader leaves it and comes back.
 *
 * `pinned` is the host's state (the jump-to-latest button lives in the composer), but every writer reads `pinnedNow`, a ref the
 * reader's own gesture sets AT ONCE. A wheel, a touch drag or a key that moves up lets go in the event itself, before the scroll it
 * causes: the browser scrolls a wheel smoothly over several frames, and a follow written by a stream token in between cancelled it,
 * so a reader could not get out of the bottom 48 px while a run streamed. A ref and not only the
 * state, because a commit already on its way still holds the old `pinned`.
 *
 * THE SCROLL EVENT ONLY RE-PINS ON THE WAY DOWN. Reaching the last `AT_BOTTOM_PX` re-pins; moving up lets go, wherever it happens.
 * Re-pinning near the bottom whichever way the reader moved is what made the first frames of a scroll up re-pin and snap back.
 * A move up that is the column shrinking under the reader (a block folding shut at the end) is not the reader: the browser clamps
 * them to the new bottom, which reads as up but lands at distance zero, and it never lets go (A2: jump to latest fell off).
 *
 * ONE WRITE IS NOT A GESTURE: a scroll event that lands where this module or the anchor (`scrollAnchor.ts`) just wrote is skipped
 * (`wrote`), so a held place near the end never re-pins a reader who left. */
import { useCallback, useEffect, useLayoutEffect, useRef, type RefObject } from "react";

/** Within this many pixels of the end the reader is at the bottom. */
export const AT_BOTTOM_PX = 48;

/** Keys that scroll a box up. */
const UP_KEYS = new Set(["ArrowUp", "PageUp", "Home"]);

export type StickToBottom = {
  /** What every writer reads: true while the thread follows the bottom. */
  pinnedNow: RefObject<boolean>;
  /** Say a scrollTop was written by code (the follow, the anchor), so the scroll event it causes is not read as the reader. */
  wrote: (box: HTMLElement) => void;
  onScroll: () => void;
  /** Lowers the height the follow compares against when the column shrinks. */
  shrank: (box: HTMLElement) => void;
};

export function useStickToBottom(boxRef: RefObject<HTMLDivElement | null>, pinned: boolean,
                                 onPinnedChange: (pinned: boolean) => void,
                                 /** Changes when new content arrived (`arrivals`): the follow runs on it, not on every commit. */
                                 arrived: string): StickToBottom {
  const pinnedNow = useRef(pinned);
  /* ONLY WHEN THE HOST'S STATE MOVES: a render that still holds the old `true` after a gesture let go must not pin again. */
  useLayoutEffect(() => { pinnedNow.current = pinned; }, [pinned]);
  const changed = useRef(onPinnedChange);
  changed.current = onPinnedChange;
  const writtenAt = useRef<number | null>(null);
  const lastTop = useRef(0);

  const wrote = useCallback((box: HTMLElement) => {
    writtenAt.current = box.scrollTop;
    lastTop.current = box.scrollTop;
  }, []);
  const setPinned = useCallback((next: boolean) => {
    if (pinnedNow.current === next) return;
    pinnedNow.current = next;
    changed.current(next);
  }, []);

  const onScroll = useCallback(() => {
    const box = boxRef.current;
    if (!box) return;
    const top = box.scrollTop;
    if (writtenAt.current !== null && Math.abs(top - writtenAt.current) < 1) {
      writtenAt.current = null;
      lastTop.current = top;
      return;
    }
    writtenAt.current = null;
    const up = top < lastTop.current - 1;
    lastTop.current = top;
    const below = box.scrollHeight - top - box.clientHeight;
    if (up && below > 1) setPinned(false);
    else if (below < AT_BOTTOM_PX) setPinned(true);
  }, [boxRef, setPinned]);

  /* THE READER'S OWN GESTURES, read before the scroll they cause. Passive: none of them is prevented. */
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    let touchY: number | null = null;
    const wheel = (event: WheelEvent) => { if (event.deltaY < 0) setPinned(false); };
    const touchStart = (event: TouchEvent) => { touchY = event.touches[0]?.clientY ?? null; };
    /* A finger moving DOWN the screen scrolls the content up. */
    const touchMove = (event: TouchEvent) => {
      const y = event.touches[0]?.clientY;
      if (touchY !== null && y !== undefined && y > touchY + 2) setPinned(false);
    };
    const key = (event: KeyboardEvent) => {
      if (UP_KEYS.has(event.key) || (event.key === " " && event.shiftKey)) setPinned(false);
    };
    box.addEventListener("wheel", wheel, { passive: true });
    box.addEventListener("touchstart", touchStart, { passive: true });
    box.addEventListener("touchmove", touchMove, { passive: true });
    box.addEventListener("keydown", key);
    return () => {
      box.removeEventListener("wheel", wheel);
      box.removeEventListener("touchstart", touchStart);
      box.removeEventListener("touchmove", touchMove);
      box.removeEventListener("keydown", key);
    };
  }, [boxRef, setPinned]);

  /* THE FOLLOW: only when NEW CONTENT arrived (`arrived`) and the column grew, or the reader asked to be pinned again (Jump to latest,
     a send). A layout effect, so the reader never sees a frame at the old place before the write. */
  const lastHeight = useRef(0);
  const wasPinned = useRef(pinned);
  useLayoutEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const grew = box.scrollHeight > lastHeight.current || !wasPinned.current;
    if (pinnedNow.current && grew) {
      box.scrollTop = box.scrollHeight;
      wrote(box);
    }
    wasPinned.current = pinnedNow.current;
    lastHeight.current = box.scrollHeight;
  }, [arrived, pinned, boxRef, wrote]);

  const shrank = useCallback((box: HTMLElement) => {
    lastHeight.current = Math.min(lastHeight.current, box.scrollHeight);
  }, []);

  return { pinnedNow, wrote, onScroll, shrank };
}
