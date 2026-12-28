/* Escape twice stops the running turn, and keeps the work done so far.
 *
 * Page-scoped: one window listener while a turn runs here, calling the SAME `stop()` the
 * Stop button calls, so the partial answer, the trace and the "stopped by you" line are
 * whatever that one path leaves. Escape already means "close this" to a menu, a sheet, the
 * inspector, a rename and an edit, and the press belongs to whichever is open (the topmost
 * claims it first); only a press that finds nothing open counts here.
 *
 * TWO PRESSES, as a terminal tool asks before it does something that cannot be taken back: the first
 * press arms and the page says "Press Esc again to stop" (`armed`), and only a second press inside
 * `ESC_AGAIN_MS` stops. A press meant to close a panel that had already closed once stopped the run
 * the owner was reading.
 *
 * NEVER WHILE A CARD OR A PLAN WAITS: a stop then withdraws the card ("Stopped by you while it was
 * waiting"), which is a decision, and a decision is a tap on the card or on Stop, never a key that
 * meant something else. `waiting` is the conversation's own state, and the card on the page is
 * checked at the press too, so a helper's card counts. */
import { useEffect, useRef, useState } from "react";

const OPEN_THING = '[role="menu"], [role="dialog"], [role="listbox"]';
/** A card or a plan waiting for the owner, wherever the page draws it (`ApprovalSheet.tsx`, `PlanCard.tsx`). */
const WAITING_THING = '[data-testid="approval-sheet"], [data-testid="plan-card"]';

/** How long the first Esc waits for the second. A terminal tool's double press is 800 ms; a page gives the hint time to be read. */
export const ESC_AGAIN_MS = 2000;

/** True when this Escape is meant for something other than the run: an open menu, sheet or
 *  inspector, or a text field that is not the composer (a rename, an edit, the palette). */
function belongsToSomethingOpen(event: KeyboardEvent): boolean {
  if (document.querySelector(OPEN_THING)) return true;
  const target = event.target;
  if (!(target instanceof HTMLElement)) return false;
  if (target.getAttribute("aria-label") === "message") return false;
  return target.isContentEditable || target.closest("input, textarea, select") !== null;
}

/** Arms on the first free press and stops on the second; returns whether the page should say "Press Esc again". */
export function useEscapeStops(running: boolean, stopping: boolean, stop: () => void, waiting = false): boolean {
  const [armed, setArmed] = useState(false);
  /* The host hands a new `stop` on most renders: read through a ref, so a re-render between the two presses does not drop the first. */
  const stopNow = useRef(stop);
  stopNow.current = stop;
  const live = running && !stopping && !waiting;
  useEffect(() => {
    if (!live) { setArmed(false); return undefined; }
    let timer: number | undefined;
    let primed = false;
    const disarm = () => { primed = false; window.clearTimeout(timer); setArmed(false); };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return;
      if (belongsToSomethingOpen(event)) return;
      if (document.querySelector(WAITING_THING)) { disarm(); return; }
      if (primed) { disarm(); stopNow.current(); return; }
      primed = true;
      setArmed(true);
      timer = window.setTimeout(disarm, ESC_AGAIN_MS);
    };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); window.clearTimeout(timer); };
  }, [live]);
  return armed && live;
}
