/* ⌘K: the answer to "where does something live", for every destination at once.
 *
 * `PaletteHost` is mounted ONCE, by the shell: it owns the chord and the dialog. The rail's foot
 * and the phone's top bar are only buttons that call `togglePalette`, so the chord has one owner
 * however many places draw a button. The dialog (PaletteSheet) rides the Radix chunk, for the lazy
 * rule `ui/Sheet.tsx` states: importing Radix eagerly put first paint over ADR-009's ceiling.
 */
import { Suspense, lazy, useSyncExternalStore } from "react";

import { useHotkey } from "./hotkeys";

const PaletteSheet = lazy(() => import("./PaletteSheet"));

let open = false;
const watchers = new Set<() => void>();
function set(next: boolean) {
  open = next;
  watchers.forEach((tell) => tell());
}
export const togglePalette = () => set(!open);

export function PaletteHost() {
  useHotkey("mod+k", "the palette", togglePalette);
  const shown = useSyncExternalStore(
    (tell) => { watchers.add(tell); return () => { watchers.delete(tell); }; }, () => open);
  /* No fallback: the sheet is the fallback's only content, and a skeleton flashing behind a
     scrim for one chunk fetch is more noticeable than nothing at all. */
  return shown ? <Suspense fallback={null}><PaletteSheet onClose={() => set(false)} /></Suspense> : null;
}
