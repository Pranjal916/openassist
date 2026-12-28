/* A row of tabs that may be wider than the screen: it scrolls sideways, brings the lit tab into view, and fades the edge where more is hidden.
 *
 * A strip that only overflowed (`overflow-x-auto` with the scrollbar hidden, as the prototype's does) ran off a phone with the last tabs ("Persona", "Audit",
 * "Appearance") out of sight and nothing to say they were there. The strip is still one line and still scrolls, so every tab can be reached by a swipe or Tab; what it
 * adds is the cue (a fade where a tab is cut, gone at the end of the strip) and a lit tab that is never the one off screen. Used by every page's tabs, so they read alike. */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

/** How far in the fade reaches, in px. */
const FADE = 36;
/** What is left of the cut tab at the very edge: dimmed, never gone. A fade to nothing made the tab that is cut look like the end of the strip (the "M" of "Memory" was a smudge);
 *  a tab that is half there, and quiet, is the peek that says the strip goes on. */
const EDGE = "rgba(0,0,0,0.4)";
/** The lit tab is kept this far from the strip's edge, so the tab next to it shows. */
const MARGIN = 24;

/** The strip as every page's tabs draw it: one line under the head, a rule beneath, scrolling sideways. */
export const STRIP = "mb-5 flex gap-1 overflow-x-auto border-b border-line";

/** The mask that fades the edge where a tab is cut: dimmed to `EDGE`, never to nothing. Exported for the test that says so (a style jsdom does not keep). */
export function maskOf(cut: { before: boolean; after: boolean }): string | undefined {
  return cut.before || cut.after
    ? `linear-gradient(to right, ${cut.before ? `${EDGE} 0, #000 ${FADE}px` : "#000 0"}, ${cut.after ? `#000 calc(100% - ${FADE}px), ${EDGE} 100%` : "#000 100%"})`
    : undefined;
}

export function ScrollNav({ label, className = STRIP, children }: { label: string; className?: string; children: ReactNode }) {
  const nav = useRef<HTMLElement>(null);
  const [cut, setCut] = useState({ before: false, after: false });
  const measure = useCallback(() => {
    const el = nav.current;
    if (!el) return;
    const before = el.scrollLeft > 1, after = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setCut((was) => (was.before === before && was.after === after ? was : { before, after }));
  }, []);
  /* The lit tab comes into view whenever the lit one changes, before paint, so the strip never shows it cut and then jumps. */
  const lit = useRef<string | null>(null);
  useLayoutEffect(() => {
    const el = nav.current;
    if (!el) return;
    const on = el.querySelector<HTMLElement>("[aria-current]");
    const now = on?.getAttribute("href") ?? null;
    if (on && now !== lit.current) {
      if (on.offsetLeft < el.scrollLeft + MARGIN) el.scrollLeft = Math.max(0, on.offsetLeft - MARGIN);
      else if (on.offsetLeft + on.offsetWidth > el.scrollLeft + el.clientWidth - MARGIN) el.scrollLeft = on.offsetLeft + on.offsetWidth - el.clientWidth + MARGIN;
    }
    lit.current = now;
    measure();
  });
  useEffect(() => {
    const el = nav.current;
    if (!el) return;
    el.addEventListener("scroll", measure, { passive: true });
    const watch = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    watch?.observe(el);
    return () => { el.removeEventListener("scroll", measure); watch?.disconnect(); };
  }, [measure]);
  const mask = maskOf(cut);
  return (
    <nav ref={nav} aria-label={label} data-cut={cut.before && cut.after ? "both" : cut.before ? "before" : cut.after ? "after" : undefined}
      style={mask ? { maskImage: mask, WebkitMaskImage: mask } : undefined}
      className={`[scrollbar-width:none] ${className}`}>
      {children}
    </nav>
  );
}
