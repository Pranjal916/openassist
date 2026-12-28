/* What the page needs to know about the window that CSS cannot say: whether there is room on the title line for the chip to take the answer itself, and where the header ends, so the panel
 * starts under it. */
import { useLayoutEffect, useState, useSyncExternalStore, type RefObject } from "react";

/** The window width from which the header's sentence shares the title line with the chip (`min-[1180px]` in `Header.tsx`, the same number): the content area is then 880 px or more. */
const ROOMY_PX = 1180;
const ROOMY = `(min-width: ${ROOMY_PX}px)`;

const subscribe = (onChange: () => void): (() => void) => {
  if (typeof matchMedia !== "function") return () => {};
  const query = matchMedia(ROOMY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
};

/** Whether the window has the room: without `matchMedia` (a test) it has. */
export const useRoomy = (): boolean => useSyncExternalStore(subscribe, () => (typeof matchMedia !== "function" ? true : matchMedia(ROOMY).matches), () => true);

/** Where `ref`'s element ends, in window pixels, kept up to date as it changes size and as the page scrolls; `drawn` is whether the element is on the page yet. */
export function useBottomOf(ref: RefObject<HTMLElement | null>, fallback: number, drawn: boolean): number {
  const [bottom, setBottom] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = (): void => setBottom(Math.max(0, Math.round(el.getBoundingClientRect().bottom)));
    measure();
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    watch?.observe(el);
    window.addEventListener("scroll", measure, { capture: true, passive: true });
    window.addEventListener("resize", measure);
    return () => { watch?.disconnect(); window.removeEventListener("scroll", measure, { capture: true }); window.removeEventListener("resize", measure); };
  }, [ref, drawn]);
  return bottom;
}

const GAP_PX = 16;

/** How far the page must stand back from the window's right edge so that a panel `panelPx` wide, fixed there, lies beside it and not over it: what of `ref`'s box reaches under the panel, and a gap.
 *  Nothing while `open` is false. Where `ref` ends does not depend on the padding this is used for, so the figure does not chase itself. */
export function useRoomFor(ref: RefObject<HTMLElement | null>, panelPx: number, open: boolean): number {
  const [room, setRoom] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !open) { setRoom(0); return; }
    const measure = (): void => setRoom(Math.max(0, Math.round(el.getBoundingClientRect().right - (window.innerWidth - panelPx - GAP_PX))));
    measure();
    /* The page's own box moves with the sidebar and the window alike, so it is watched as `useBottomOf` watches the header; the window's width alone can move it too. */
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    watch?.observe(el);
    window.addEventListener("resize", measure);
    return () => { watch?.disconnect(); window.removeEventListener("resize", measure); };
  }, [ref, panelPx, open]);
  return room;
}
