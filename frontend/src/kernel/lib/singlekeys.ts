/* THE SINGLE-KEY SWITCH: whether a bare letter decides anything. On, J and K move through the Approvals queue and Y, T and N decide the
 * card in front of you, the same keys any other approval card that has focus answers to (in a chat, in Models, on a one-turn page);
 * off, no letter does, and a card is decided by pressing its button. Chords with a modifier (⌘K) are not single keys and are never switched.
 *
 * Kept in this browser, as the trace dial is: a phone has no keyboard and a desk has one, so the answer belongs to the device. A private
 * window or blocked storage just starts it on. Another tab of this browser changing it (the `storage` event) changes it here too, so a
 * tab that was told off cannot keep deciding on a letter. */
import { useSyncExternalStore } from "react";

const KEY = "oa.single-keys";

function start(): boolean {
  try { return window.localStorage.getItem(KEY) !== "off"; } catch { return true; }
}

let current = start();
const listeners = new Set<() => void>();

function apply(on: boolean): boolean {
  if (on === current) return false;
  current = on;
  listeners.forEach((listener) => listener());
  return true;
}

export function setSingleKeys(on: boolean): void {
  if (!apply(on)) return;
  try { window.localStorage.setItem(KEY, on ? "on" : "off"); } catch { /* a convenience, not state */ }
}

if (typeof window !== "undefined") {
  /* `key` is null when the whole store was cleared, which starts it on again. */
  window.addEventListener("storage", (e) => { if (e.key === KEY || e.key === null) apply(start()); });
}

export function useSingleKeys(): boolean {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    () => current,
  );
}
