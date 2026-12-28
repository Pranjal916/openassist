/* The toast: one line saying what a press just did (the chat mode chosen, a schedule saved, a
 * task started, a decision taken that can still be undone). A status region, not an alert: nothing failed and nothing
 * needs an answer. It rises once (motion budget entry 14, `.toast-in`). An `action` is a real button in it, so a
 * toast that offers a way back is reachable by keyboard and read out by a screen reader with its offer.
 *
 * TOASTS STACK. Every toast is drawn into ONE fixed column (`toastStack`), the newest on top, so two up at once (an Undo and a "saved") sit one above the
 * other and never overlap; a toast's words wrap inside the column instead of running out of the window, and what the toast is about is the part that is cut.
 */
import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** How long it stays up. */
const SHOWN_MS = 3600;

const STACK = "data-toast-stack";

/** The one column every toast is drawn in, made on first use and kept: it is the page's, not a page's own, so a toast that outlives its page still has its place. It lets
 *  the pointer through everywhere but on a toast. On a phone it sits above the tab bar, and above a chat's box while one is drawn (`--toast-floor`, which the box
 *  publishes): the bar's line is where the box's Send is. */
function toastStack(): HTMLElement {
  const found = document.querySelector<HTMLElement>(`[${STACK}]`);
  if (found) return found;
  const made = document.createElement("div");
  made.setAttribute(STACK, "");
  made.className = "pointer-events-none fixed bottom-6 left-1/2 z-50 flex w-max max-w-[min(35rem,90vw)] -translate-x-1/2 flex-col-reverse items-stretch gap-2 max-nav:bottom-[max(calc(5.5rem+env(safe-area-inset-bottom)),calc(var(--toast-floor,0px)+0.5rem))]";
  document.body.appendChild(made);
  return made;
}

export function Toast({ message, onGone, testId = "toast", action, lasts = SHOWN_MS, onStay, children }: {
  message: string; onGone: () => void; testId?: string;
  /** A button after the words, such as Undo. */
  action?: { label: string; run: () => void; keys?: string };
  /** How long it stays, where the caller's own clock decides (an Undo toast lasts as long as its hold). */
  lasts?: number;
  /** Told when the owner is on the toast (the pointer over it, or focus in it) and when neither is any more, and false when the toast goes. */
  onStay?: (staying: boolean) => void;
  /** What the words are about, after them; the caller draws it as text. */
  children?: ReactNode;
}) {
  // The latest onGone, read at fire time: an inline closure must not re-arm the timer.
  const gone = useRef(onGone);
  gone.current = onGone;
  const stay = useRef(onStay);
  stay.current = onStay;
  const on = useRef({ over: false, focus: false });
  const tell = (part: "over" | "focus", value: boolean) => { on.current[part] = value; stay.current?.(on.current.over || on.current.focus); };
  useEffect(() => () => stay.current?.(false), []);
  useEffect(() => {
    const timer = setTimeout(() => gone.current(), lasts);
    return () => clearTimeout(timer);
  }, [message, lasts]);
  return createPortal(
    <div role="status" data-testid={testId}
      onPointerEnter={() => tell("over", true)} onPointerLeave={() => tell("over", false)} onFocus={() => tell("focus", true)} onBlur={() => tell("focus", false)}
      style={{ boxShadow: "var(--shadow-3)" }}
      className="toast-in pointer-events-auto flex items-center gap-2.5 rounded-in bg-fg px-3.5 py-2 text-ui font-medium text-bg">
      {/* THE WORDS AND WHAT THEY ARE ABOUT ARE ONE LINE WITH ONE SPACE BETWEEN: as two flex items the toast's gap stood before the "·" and read as a double space. */}
      <span className="flex min-w-0 items-baseline">
        <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{children ? `${message} ` : message}</span>
        {children ? <span className="min-w-0 shrink truncate opacity-75">{children}</span> : null}
      </span>
      {action ? (
        <button type="button" onClick={action.run} aria-keyshortcuts={action.keys}
          className="shrink-0 cursor-pointer rounded-in border-0 bg-transparent px-1 font-semibold text-inherit underline active:opacity-75">
          {action.label}
        </button>
      ) : null}
    </div>,
    toastStack(),
  );
}
