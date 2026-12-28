/* A handle on a column's edge that resizes it: the WAI-ARIA window-splitter pattern, followed as written.
 *
 * `role="separator"` with `aria-orientation="vertical"`, `aria-valuenow/min/max`, `aria-controls` and a label; focusable with Tab. Arrow keys move
 * `STEP` px (`STEP_BIG` with Shift), Home and End go to the limits, Enter and a double-click put the default back. A drag captures the pointer, turns text
 * selection off while it lasts, applies the width each move and saves it once, on release. The arithmetic of what fits stays `columns.ts`'s: this
 * only says what the owner asked for. `scale` is how far the width moves per pixel of drag: 2 for a centred column, whose two edges move together. */
import { useRef, type KeyboardEvent, type PointerEvent } from "react";

export const STEP = 16;
export const STEP_BIG = 64;

export function Splitter({ label, controls, value, min, max, reset, onChange, scale = 1, className = "relative self-stretch" }: {
  label: string;
  /** The id of the element the handle resizes. */
  controls?: string;
  value: number;
  min: number;
  max: number;
  /** The width Enter and a double-click put back. */
  reset: number;
  /** A new width, clamped; `done` is false while a drag is still moving and true when the width should be kept. */
  onChange: (width: number, done: boolean) => void;
  scale?: number;
  /** Where the zero-width holder stands: in a row's flow by default (it takes no width, so the columns' arithmetic is untouched), or placed by the caller. */
  className?: string;
}) {
  const drag = useRef<{ x: number; from: number; last: number } | null>(null);
  const clamp = (width: number) => Math.round(Math.min(max, Math.max(min, width)));

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? STEP_BIG : STEP;
    const next = e.key === "ArrowRight" ? value + step : e.key === "ArrowLeft" ? value - step : e.key === "Home" ? min : e.key === "End" ? max
      : e.key === "Enter" ? reset : null;
    if (next === null) return;
    e.preventDefault();
    onChange(clamp(next), true);
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* a pointer the browser no longer tracks: the drag still follows moves */ }
    drag.current = { x: e.clientX, from: value, last: value };
    document.body.style.userSelect = "none";
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const held = drag.current;
    if (!held) return;
    const next = clamp(held.from + (e.clientX - held.x) * scale);
    if (next !== held.last) {
      held.last = next;
      onChange(next, false);
    }
  };
  const end = (e: PointerEvent<HTMLDivElement>) => {
    const held = drag.current;
    if (!held) return;
    drag.current = null;
    document.body.style.userSelect = "";
    try { e.currentTarget.releasePointerCapture(e.pointerId); } catch { /* already released */ }
    onChange(held.last, true);
  };

  return (
    <div className={`w-0 shrink-0 max-nav:hidden ${className}`}>
      <div role="separator" aria-orientation="vertical" aria-label={label} aria-controls={controls} aria-valuenow={value} aria-valuemin={min}
        aria-valuemax={max} tabIndex={0} data-testid="splitter" onKeyDown={onKeyDown} onPointerDown={onPointerDown} onPointerMove={onPointerMove}
        onPointerUp={end} onPointerCancel={end} onDoubleClick={() => onChange(reset, true)}
        className="group absolute inset-y-0 left-0 z-10 w-2 -translate-x-1/2 cursor-col-resize touch-none outline-none pointer-coarse:w-6">
        <span aria-hidden className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-transparent transition-colors group-hover:bg-brand group-focus-visible:w-0.5 group-focus-visible:bg-brand" />
      </div>
    </div>
  );
}
