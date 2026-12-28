/* A LONG PRESS, for the verbs a row keeps out of sight: a finger held on the row for half a second does what a right-click does
 * with a mouse. Touch and pen only (a mouse has the context menu), and a finger that moves is scrolling and cancels it. The click
 * that a held finger ends with is swallowed, so opening a row's verbs never also opens the row. */
import { useRef, type PointerEvent, type MouseEvent } from "react";

/** How long a finger must stay down. */
const HOLD_MS = 500;
/** How far it may drift before it is a scroll and not a hold. */
const DRIFT_PX = 10;

export function useLongPress(onHold: () => void) {
  const timer = useRef<number | undefined>(undefined);
  const from = useRef<{ x: number; y: number } | null>(null);
  const held = useRef(false);
  const stop = () => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
    from.current = null;
  };
  /* The click that ends a hold follows the lift at once; a lift that makes none (the browser took the hold for its own menu) must not
     leave the next, real click on this row swallowed. */
  const lifted = () => {
    stop();
    if (held.current) window.setTimeout(() => { held.current = false; }, 50);
  };
  return {
    onPointerDown: (event: PointerEvent) => {
      if (event.pointerType === "mouse") return;
      held.current = false;
      stop();
      from.current = { x: event.clientX, y: event.clientY };
      timer.current = window.setTimeout(() => { held.current = true; stop(); onHold(); }, HOLD_MS);
    },
    onPointerMove: (event: PointerEvent) => {
      const start = from.current;
      if (start && Math.hypot(event.clientX - start.x, event.clientY - start.y) > DRIFT_PX) stop();
    },
    onPointerUp: lifted,
    onPointerCancel: lifted,
    onPointerLeave: stop,
    onClickCapture: (event: MouseEvent) => {
      if (!held.current) return;
      held.current = false;
      event.preventDefault();
      event.stopPropagation();
    },
  };
}
