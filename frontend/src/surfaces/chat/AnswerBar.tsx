/* THE BAR UNDER AN ANSWER, drawn as the prototype's `abar`: Details, Copy and Regenerate as buttons, then the receipt on the same
 * wrapping row. Details is the trace's disclosure (`Timeline.tsx` holds whether it is open) and the one control that needs a trace.
 * Copy and Regenerate belong to the answer, so each is drawn only where it has something to act on: a running turn has no whole
 * answer to copy yet, and an answer with no question above it cannot be asked again.
 */
import type { ReactNode } from "react";

import { Icon, type IconName } from "../../kernel/ui/Icon";

const BUTTON = "inline-flex h-7 pointer-coarse:h-11 min-w-7 pointer-coarse:min-w-11 cursor-pointer items-center justify-center gap-1.5 "
  + "rounded-in border-0 bg-transparent px-2.5 text-meta font-[550] text-fg-dimmer hover:bg-surface-3 hover:text-fg "
  + "aria-expanded:bg-brand-soft aria-expanded:text-brand";

function Act({ icon, label, shown, onClick, ...rest }: {
  icon: IconName; label: string; shown?: boolean; onClick: () => void; "aria-expanded"?: boolean; "data-testid"?: string;
}) {
  return (
    <button type="button" className={BUTTON} onClick={onClick} aria-label={shown ? undefined : label} {...rest}>
      <Icon name={icon} size={15} />{shown ? label : null}
    </button>
  );
}

/** Which version of the answer this is and a way to move: the prototype's `1 / 2`, drawn only where an answer was asked again. */
export type Pager = { at: number; of: number; go: (to: number) => void };

function Versions({ at, of, go }: Pager) {
  const step = "grid size-6 pointer-coarse:size-11 cursor-pointer place-items-center rounded-in border-0 bg-transparent text-fg-dimmer "
    + "hover:enabled:bg-surface-3 hover:enabled:text-fg disabled:cursor-default disabled:opacity-35";
  return (
    <>
      <span role="group" aria-label="Answer version" className="inline-flex items-center gap-0.5 text-meta tnum text-fg-dimmer">
        <button type="button" className={step} aria-label="Previous version" disabled={at <= 1} onClick={() => go(at - 1)}>
          <Icon name="chevron-left" size={14} />
        </button>
        {at} / {of}
        <button type="button" className={step} aria-label="Next version" disabled={at >= of} onClick={() => go(at + 1)}>
          <Icon name="chevron-right" size={14} />
        </button>
      </span>
      <span aria-hidden="true" className="mx-1 h-3.5 w-px bg-line-hi" />
    </>
  );
}

export function AnswerBar({ open, onToggle, onCopy, onAgain, onFork, pager, children }: {
  /** Details is drawn when there is a trace to open; `open` is whether it is. */
  open?: boolean;
  onToggle?: () => void;
  onCopy?: () => void;
  onAgain?: () => void;
  /** Fork the conversation at this answer into a new one. */
  onFork?: () => void;
  /** The versions of this answer, when it was asked again. */
  pager?: Pager;
  /** The receipt, after the buttons on the same row. */
  children?: ReactNode;
}) {
  return (
    <div data-testid="answer-bar" className="mt-2.5 flex flex-wrap items-center gap-0.5">
      {pager && pager.of > 1 ? <Versions {...pager} /> : null}
      {onToggle ? (
        <Act icon="layers" label="Details" shown onClick={onToggle} aria-expanded={Boolean(open)} data-testid="timeline-toggle" />
      ) : null}
      {onCopy ? <Act icon="copy" label="Copy answer" onClick={onCopy} /> : null}
      {onAgain ? <Act icon="refresh" label="Regenerate" onClick={onAgain} /> : null}
      {onFork ? <Act icon="fork" label="Fork from here" onClick={onFork} /> : null}
      {children}
    </div>
  );
}
