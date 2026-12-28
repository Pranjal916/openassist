/* THE TRACE DIAL: how much of a turn's trace is drawn, one value for the whole thread.
 *
 * `quiet` draws the receipt only, `normal` the spans, `everything` adds thinking and the
 * prompt's sections. It is one dial for every turn on screen (the page's own), kept in this
 * browser as a convenience: a private window or blocked storage just starts at `normal`.
 * Only the lazy trace section imports this, so none of it rides the first screen.
 */
import { useSyncExternalStore } from "react";

import type { TraceDial } from "./traceshape";

const KEY = "oa.trace-dial";
export const DIALS: readonly TraceDial[] = ["quiet", "normal", "everything"];
const valid = (v: unknown): v is TraceDial => DIALS.includes(v as TraceDial);

function start(): TraceDial {
  try {
    const asked = new URLSearchParams(window.location.search).get("dial");
    if (valid(asked)) return asked;
    const kept = window.localStorage.getItem(KEY);
    if (valid(kept)) return kept;
  } catch { /* storage or location unavailable: the default stands */ }
  return "normal";
}

let current: TraceDial = start();
const listeners = new Set<() => void>();

export function setDial(next: TraceDial): void {
  if (next === current) return;
  current = next;
  try { window.localStorage.setItem(KEY, next); } catch { /* a convenience, not state */ }
  listeners.forEach((listener) => listener());
}

export const cycleDial = (): void =>
  setDial(DIALS[(DIALS.indexOf(current) + 1) % DIALS.length]!);

export function useTraceDial(): TraceDial {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    () => current,
  );
}
