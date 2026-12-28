/* ONE QUIET LINE FOR WORK THAT IS GOING ON, which opens to its detail when the reader asks and never on its own: the chat's tool steps, and
 * (for the subagents lane) each helper's row. A transcript is the model: a running thing is one line with a live mark, and its
 * detail is one click away, so the words being read are never pushed down by a list growing above them.
 *
 * THE READER'S TOGGLE IS THE ONLY OPENER. `live` changes the mark and nothing else; the detail is rendered only while open, so a closed line
 * costs its detail nothing. The line is one row (`truncate`): its height does not change as its words do. A real `<button aria-expanded>`,
 * never `<details>` (Chromium gives `<summary>` the role `group`). */
import { useState, type ReactNode } from "react";

import { Icon } from "./Icon";
import { TAP } from "./kit";
import { ThinkingMark } from "./Thinking";

export function LiveLine({ label, live = false, children, testId, open: controlled, onOpenChange, className = "" }: {
  /** What the line says: one row, cut with an ellipsis rather than wrapped. */
  label: ReactNode;
  /** The work is going on now: the line wears the thinking mark. */
  live?: boolean;
  /** The detail, drawn under the line only while it is open. */
  children?: ReactNode;
  testId?: string;
  /** Controlled use: the host keeps whether it is open (for one that a link opens, `?helper=`). Left out, the line keeps it. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  className?: string;
}) {
  const [own, setOwn] = useState(false);
  const open = controlled ?? own;
  const toggle = () => { setOwn(!open); onOpenChange?.(!open); };
  return (
    <div data-testid={testId} data-live={live ? "true" : undefined} className={className}>
      <button type="button" aria-expanded={open} onClick={toggle} disabled={children == null}
        className={`flex max-w-full cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-left text-body text-fg-dimmer
                    hover:text-fg-dim disabled:cursor-default ${TAP}`}>
        <span aria-hidden="true" className="chevron-turn inline-flex shrink-0" data-open={open ? "true" : undefined}>
          <Icon name="chevron-down" size={14} />
        </span>
        {live ? <span className="inline-flex shrink-0"><ThinkingMark size={12} /></span> : null}
        <span className="min-w-0 truncate">{label}</span>
      </button>
      {open && children != null ? <div className="mt-2">{children}</div> : null}
    </div>
  );
}
