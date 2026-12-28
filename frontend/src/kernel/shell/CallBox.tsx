/* THE EXACT CALL ON AN APPROVAL CARD: its labelled target fields, the action box, a memory edit's pair, and the lift that brings the box
 * into sight. Every value is drawn as text (`Shown`): the agent's container can rewrite an approval row, so a value is never markup. */
import { useEffect, useRef, type RefObject } from "react";

import { insets, type BoxSeen } from "../lib/boxseen";
import type { CardField } from "../lib/cardTitle";
import { LOOKALIKE_NOTICE, LOOKALIKE_WORDS } from "../lib/lookalike";
import { Fold } from "../ui/kit";
import { Shown } from "../ui/Shown";
import type { editPair } from "./cardEdit";

// The action box, capped at about ten lines (twelve under the nav width, where a path wraps often) and scrolling inside itself. It never
// shrinks: a card held to the sheet's height scrolls its body instead, so a phone has one scroller to read a call of up to twelve lines in.
const ACTION_BOX = "my-1.5 max-h-[12.5rem] max-nav:max-h-[14.5rem] shrink-0 overflow-y-auto whitespace-pre-wrap [overflow-wrap:anywhere] rounded-in "
  + "bg-surface-2 px-3 py-2 font-mono text-meta text-fg";
/** How much of a long call's box the card lifts into sight as it opens: its first two lines and the padding above them. */
const BOX_LINES = 48;
const UNSHOWABLE = "(the action could not be shown — deny it)";

/** The target and the content, each on a labelled line of its own, whole: wrapped, scrolled when long, never cut at the tail. */
export function CallFields({ fields }: { fields: readonly CardField[] }) {
  if (!fields.length) return null;
  return (
    <dl data-testid="approval-fields" className="m-0 mb-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-meta">
      {fields.map((field) => (
        <div key={field.label} className="contents">
          <dt className="text-fg-dimmer">{field.label}:</dt>
          <dd data-testid={`approval-field-${field.label.toLowerCase()}`}
            className="m-0 max-h-24 overflow-y-auto whitespace-pre-wrap rounded-sm bg-surface-2 px-2 py-0.5 font-mono text-fg [overflow-wrap:anywhere]">
            <Shown text={field.value} lines={field.lines} />
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** The action box. `compact` is the Overview strip's one (`chip`) or two (`row`) line box. */
export function ActionBox({ boxRef, text, shown, overflows, compact }: {
  boxRef: RefObject<HTMLElement | null>; text: string; shown: string; overflows: boolean; compact?: "chip" | "row";
}) {
  const className = compact
    ? `m-0 overflow-hidden whitespace-pre-wrap font-mono text-meta leading-[1.25rem] text-fg-dim [overflow-wrap:anywhere] ${compact === "chip" ? "max-h-[1.25rem]" : "max-h-[2.5rem]"}`
    : ACTION_BOX;
  return (
    <pre data-testid="approval-action" ref={(el) => { boxRef.current = el; }} tabIndex={overflows ? 0 : undefined} className={className}>
      {text ? <Shown text={shown} lines /> : UNSHOWABLE}
    </pre>
  );
}

/** A memory-line replace as its changed words, with the whole call behind a fold the owner must open while the gateway says it continues. */
export function EditPairBox({ boxRef, pair, shown, overflows, onOpened }: {
  boxRef: RefObject<HTMLElement | null>; pair: NonNullable<ReturnType<typeof editPair>>; shown: string; overflows: boolean; onOpened: () => void;
}) {
  return (
    <div data-testid="approval-edit-pair" ref={(el) => { boxRef.current = el; }} tabIndex={overflows ? 0 : undefined} className={ACTION_BOX}>
      {pair.file ? <p data-testid="approval-edit-file" className="m-0 text-meta text-fg-dim"><Shown text={pair.file} /></p> : null}
      <p className="m-0 text-fg-dim">− <Shown text={pair.before} /></p>
      <p className="m-0">+ <Shown text={pair.after} /></p>
      {pair.tail ? <p data-testid="approval-edit-tail" className="m-0 text-meta text-fg-dim">
        will add<Shown text={pair.tail} /></p> : null}
      <Fold label="whole call" className="mt-1 text-meta text-fg-dim" onOpenChange={(open) => { if (open) onOpened(); }}>
        <pre data-testid="approval-action" className="m-0 mt-1 whitespace-pre-wrap [overflow-wrap:anywhere]">
          <Shown text={shown} lines />
        </pre>
      </Fold>
    </div>
  );
}

/** A lookalike letter, in sight: a target field spelled one out, or the server's card text opens with its notice row. */
export function LookalikeLine({ fields, shown }: { fields: readonly CardField[]; shown: string }) {
  return fields.some((field) => field.lookalike) || shown.includes(LOOKALIKE_NOTICE)
    ? <p data-testid="approval-lookalike" role="note" className="m-0 mb-1 text-meta font-semibold text-signal">{LOOKALIKE_WORDS}</p>
    : null;
}

/** The card body scrolls itself so the call's box clears the verbs. A call longer than its box lifts once, to its first lines; a call the
 *  window cut is brought into view as far as its last line, and given back once seen. A call longer than its box still waits to be read. */
export function useBodyLift(refs: { body: RefObject<HTMLDivElement | null>; box: RefObject<HTMLElement | null>; verbs: RefObject<HTMLElement | null> },
  box: BoxSeen, off: boolean) {
  const lifted = useRef(0);
  const raised = useRef(false);
  const { body: bodyRef, box: boxRef, verbs: verbsRef } = refs;
  useEffect(() => {
    const body = bodyRef.current, el = boxRef.current;
    if (off || !body || !el) return;
    if (box.overflows) {
      if (raised.current) return;
      raised.current = true;
      const at = body.getBoundingClientRect(), top = el.getBoundingClientRect().top;
      const over = top + BOX_LINES - at.bottom;
      if (over > 0) body.scrollTop += Math.min(over, Math.max(0, top - at.top));
      return;
    }
    // Once seen, give back only as far as keeps the call's last line in the body (a phone's body does not grow when the line goes).
    if (!box.covered) {
      const room = body.getBoundingClientRect().bottom - (el.getBoundingClientRect().bottom - insets(el)[1]);
      body.scrollTop -= Math.min(lifted.current, Math.max(0, room));
      lifted.current = 0;
      return;
    }
    // As far as the call's last line, not the box's foot: where the What line and the call cannot both fit, the call wins.
    const over = el.getBoundingClientRect().bottom - insets(el)[1] - body.getBoundingClientRect().bottom;
    const note = verbsRef.current?.querySelector("[data-testid='approval-covered']")?.getBoundingClientRect().height ?? 0;
    if (over + 4 > 0) { body.scrollTop += over + 4; lifted.current = note ? note + 8 : 0; }
  }, [off, box.covered, box.overflows, bodyRef, boxRef, verbsRef]);
}
