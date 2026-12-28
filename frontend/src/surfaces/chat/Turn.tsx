/* ONE TURN'S SHAPES: the question, the answer, and the pause that stops one mid-way.
 *
 * `Thread.tsx` is composition and routing, and this file is neither. The two files
 * answer two questions. `Thread.tsx` decides WHICH turns exist and in what order: one
 * timeline out of two lists, which branch is being looked at, which stored row a live
 * turn is already drawing. This file decides what ONE of them looks like. Nothing here
 * knows about branches, and nothing there knows about a bubble's corners.
 *
 * The thing neither must get wrong: **an irreversible action pauses mid-turn**, and the
 * pause has to be visible in the conversation where it happened, showing the actual command
 * rather than the tool's name. That lives here now, in one place, which is the point — two
 * renderings of an approval is two chances to describe an irreversible action differently.
 */
import type { ReactNode } from "react";

import type { DecideResult } from "../../kernel/lib/approvaltypes";
import type { Approval } from "../../kernel/lib/turntypes";
import { ApprovalCard } from "../../kernel/shell/ApprovalCard";
import { type Verb } from "../../kernel/shell/decisionRecords";

/** ONE SHAPE FOR A QUESTION AND ANOTHER FOR AN ANSWER, which is what the design draws and
 *  what this did not.
 *
 *  Both used to be the same slab with a rule down its left and the word "you" or "OpenAssist"
 *  in small caps above it, so a conversation read as a list of identical blocks and the
 *  only thing separating a question from its answer was a label you had to read. The design
 *  gives the question a right-aligned plate — short, raised, the corner nearest the answer
 *  squared off — and gives the answer the full measure with no plate at all, because the
 *  answer is the thing being read and a box around prose is a box around prose.
 *
 *  The consequence is that the labels go: a right-aligned bubble is already "you", and
 *  nothing on the left is anybody else. That is ~2 words per turn off a screen the owner's
 *  own audit named as one of the four wordiest.
 *
 *  `turn` is still what `.row-actions` hangs off — see index.css. The verbs a turn offers
 *  are hidden until you are on it, because they are on EVERY turn and printing them made
 *  them the most repeated words in the transcript. */
export function Asked({ children, below }: { children: ReactNode; below?: ReactNode }) {
  return (
    <div className="turn py-2">
      <div className="flex justify-end">
        {/* `relative`: the hidden "You said:" is placed against its own bubble, not the page (a long thread put it below the window). */}
        <div className="relative min-w-0 max-w-[82%] max-nav:max-w-[92%] bg-surface-3 text-fg text-lead
                        rounded-l rounded-br-in px-4 py-3 whitespace-pre-wrap">
          <span className="sr-only">You said: </span>
          {children}
        </div>
      </div>
      {/* The question's own bar (its versions and its pencil), under the plate and on the turn, not inside the plate. */}
      {below}
    </div>
  );
}

export function Answered({ tone, children }: {
  tone?: "pending" | "bad" | "paused"; children: ReactNode;
}) {
  /* THE RULE AND THE PADDING ARE ALWAYS THERE; ONLY THE COLOUR CHANGES. A failed or
     streaming answer used to get `border-l-2 pl-3` that a settled one did not, so an answer
     was 14px narrower while it was arriving and jumped wider the instant it finished — text
     you are in the middle of reading reflowing under your eyes, on every turn, because the
     turn stopped being pending. It is the moving frame again at the scale of one message.

     `border-l-transparent` rather than no border: a transparent rule occupies its 2px, so
     the settled turn and the pending one are the same width and only the colour carries the
     state. Colour is not the only signal either — a bad turn keeps everything else it had —
     so nothing is lost by the tone being the only thing this switches.

     `paused` is `--signal`, the control-surface's ONE amber and its one meaning: "something
     is waiting on you". It is deliberately not `bad` — a paused turn has not failed,
     and painting it the same red as one that has is the exact lie Retry used to tell under
     it — and not `pending` either, which is `--line-hi`, a neutral "still arriving" that a
     run genuinely waiting on a human tap is not. */
  const rule = tone === "bad" ? "border-l-stop"
    : tone === "paused" ? "border-l-signal"
    : tone === "pending" ? "border-l-line-hi" : "border-l-transparent";
  return (
    <div className={`turn py-2 border-l-2 pl-3 ${rule}`}>
      <div className="relative text-lead min-w-0 [&>:not([data-testid=timeline])]:max-w-[var(--measure)]">
        <span className="sr-only">The assistant said: </span>
        {children}
      </div>
    </div>
  );
}

/** Kept as the one shape a non-user, non-assistant row takes — a server status line. */
export function Bubble({ role, tone, below, children }: {
  role: string; tone?: "pending" | "bad" | "paused"; children: ReactNode;
  /** A question's bar under its plate (`QuestionActions`); an answer's is its own `AnswerBar`. */
  below?: ReactNode;
}) {
  return role === "user"
    ? <Asked below={below}>{children}</Asked>
    : <Answered tone={tone}>{children}</Answered>;
}

/** The pause, decided where it was asked: one `ApprovalCard` per held call, drawn to the
 *  design's card and nothing around it: the card's chip and the composer's line say it waits. The
 *  decided record outlives the card (`DecisionRecords`, rendered by the thread per trace),
 *  because the `resumed` frame empties `approvals` the moment the run continues.
 *
 *  `onDecided` is `Chat.tsx`'s bridge to `useChatTurn`'s `resume()` — wired here
 *  rather than left for `ApprovalCard` to reach for, because a card knows nothing about
 *  turns or queues, only that a tap happened. `traceId` is threaded down to it because that
 *  is the only id `resume()` can use: this turn's local `key` means nothing to the hook that
 *  is about to write the second leg back into it. */
export function PausedForApproval({ approvals, traceId, onDecided }: {
  approvals: Approval[]; traceId?: string;
  onDecided?: (traceId: string, verb: Verb, answered?: Promise<DecideResult>) => void;
}) {
  return (
    <div>
      {approvals.map((one) => (
        <ApprovalCard key={one.id} row={one}
          onDecided={traceId && onDecided
            ? (verb, answered) => onDecided(traceId, verb, answered) : undefined} />
      ))}
    </div>
  );
}
