/* Every keystroke this shell claims, in one place, with one listener.
 *
 * Every chord registers here instead of each component owning a
 * `window.addEventListener("keydown", …)` and its own matcher, unaware of the others:
 * otherwise a chord claimed twice would fire both handlers, in mount order, with no error
 * anywhere. Here a second claim on a live chord is an error, not a second handler.
 *
 * THE CONFLICT IS THE POINT, not the deduplication. A registry that silently kept the last
 * writer would be the same defect with better plumbing, so a second claim on a live chord
 * keeps the FIRST binding — deterministic, whatever order the tree mounts in — and reports
 * the collision through the same beacon a thrown render uses.
 *
 * NOT A KEYMAP THE OWNER EDITS. The chords that matter (⌘K, ⌘,) are the ones every desktop
 * application on this machine already uses for the same thing — which is the entire argument
 * for them and the reason they are not configurable. If that changes, this registry is where
 * the saved map would be read.
 */
import { useEffect } from "react";

import { report } from "../lib/clientError";

/** A chord, spelled the way it reads: `mod+k`, `mod+shift+f`, `mod+,`.
 *
 *  `mod` is ⌘ on this machine and Ctrl everywhere else, matched as either (`metaKey ||
 *  ctrlKey`): a Linux browser is a real way to reach this surface, and a binding that works
 *  on one platform is a binding half the users cannot find. */
export type Chord = string;

type Binding = { chord: Chord; label: string; run: () => void };

/** Live bindings, in claim order. A module-level map rather than a context, because the
 *  listener has to survive every re-render of every component that registers into it and
 *  because a hotkey is a property of the DOCUMENT, not of a subtree. */
const bindings = new Map<Chord, Binding[]>();
const collisions: string[] = [];

function spell(event: KeyboardEvent): Chord | null {
  // The one chord with no modifier: a panel that is open claims it while it is open, and
  // frees it on unmount, so it is never prevented on a screen with nothing open.
  if (event.key === "Escape" && !event.isComposing) return "escape";
  if (!(event.metaKey || event.ctrlKey)) return null;
  const key = event.key.toLowerCase();
  // A bare modifier press is not a chord. Without this, holding ⌘ spells `mod+meta`, which
  // matches nothing — harmless, but it makes every log of this function unreadable.
  if (key === "meta" || key === "control" || key === "shift" || key === "alt") return null;
  return `mod+${event.shiftKey ? "shift+" : ""}${key}`;
}

let listening = false;

function listen() {
  if (listening) return;
  listening = true;
  window.addEventListener("keydown", (event: KeyboardEvent) => {
    const chord = spell(event);
    if (!chord) return;
    const claim = bindings.get(chord)?.[0];
    if (!claim) return;
    /* PREVENTED ONLY WHEN SOMETHING ACTUALLY RAN: preventing the default for every ⌘-chord
       would take ⌘R, ⌘L and ⌘F away from the browser to serve a few bindings that do not want
       them. */
    event.preventDefault();
    claim.run();
  });
}

/** Claim a chord for as long as this component is mounted.
 *
 *  `run` is read through a ref-free closure on purpose: the hook re-registers whenever
 *  `run` changes identity, which is every render for an inline arrow. That is fine and it
 *  is what keeps the handler current — registration is a map write, and the alternative (a
 *  ref, updated in an effect) is the shape that ships a handler closed over last render's
 *  state. The conflict check ignores a re-claim by the same label for exactly this reason. */
export function useHotkey(chord: Chord, label: string, run: () => void): void {
  useEffect(() => {
    listen();
    const claims = bindings.get(chord) ?? [];
    const other = claims.find((c) => c.label !== label);
    if (other) {
      const line = `${chord} is claimed by both ${other.label} and ${label}`;
      if (!collisions.includes(line)) {
        collisions.push(line);
        report({ kind: "window", where: "hotkeys", message: line });
      }
    }
    const mine: Binding = { chord, label, run };
    claims.push(mine);
    bindings.set(chord, claims);
    return () => {
      const rest = (bindings.get(chord) ?? []).filter((c) => c !== mine);
      if (rest.length) bindings.set(chord, rest);
      else bindings.delete(chord);
    };
  }, [chord, label, run]);
}
