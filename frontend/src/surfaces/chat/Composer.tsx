/* The composer: the shared ask box (`kernel/ui/AskBox.tsx`) with the mode (Manual, Accept edits, Plan, Auto) under the text (on a phone one button that names it), the
 * conversation's model pill beside Send, all on one row, and under it at a desk what the mode asks for and the key, as the prototype's foot has them.
 *
 * Send is the box's round control, and while a turn runs it is Stop: there is never a moment when both are
 * meaningful, and Stop stays on screen however the thread is scrolled, so the control that ends a run is never
 * looked for. Enter sends, and while a turn runs the words go to it (a steer: the agent reads them after its step, `useChatTurn`); Shift+Enter is a newline; ⌘/Ctrl+Enter while busy
 * stops; Esc twice stops, or interrupts when a message is waiting, and the first press says so above the box (`useEscapeStops`).
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Link } from "react-router-dom";

import { AskBox } from "../../kernel/ui/AskBox";
import { Button } from "../../kernel/ui/kit";
import { Kbd } from "../../kernel/ui/Kbd";
import type { PermissionMode } from "../../contract/wire";
import { ModeSeg } from "./ModeSeg";
import { MODE_SCOPE } from "./modes";
import { assistantName } from "../../kernel/lib/api";
import { STUCK } from "../../kernel/lib/stillpaused";
import { useTurnStore } from "../../kernel/lib/TurnStore";
import { AttachButton, Thumbs } from "./Attach";

export type { ChainHealth, ChainMember } from "../../kernel/lib/modelchoice";

/** How long Stop ignores a press after it takes Send's place. Send turns into Stop under the pointer, so the second
 *  half of a double click (or a quick second tap) landed on Stop and cancelled the message it had just sent. A real stop half a second later still works, and Esc is never held back. */
export const STOP_ARMS_MS = 600;

/** Send and Stop as one pair: Stop ignores a press for `STOP_ARMS_MS` after a send from this box, so the click that sent
 *  cannot also stop. A second Send in that moment is the same press again when the box is empty or holds the words just sent
 *  (Enter twice, a double tap), and does nothing. Other words typed and sent in that moment are NOT swallowed silently: they
 *  stay in the box and `held` says they are not sent yet, until the next press or edit. A run this box did not start (a
 *  reload mid-run, another tab) is stoppable at once. Esc is never held back. */
export function useArmedStop(draft: string, onSend: () => void, onStop: () => void):
    { send: () => void; stop: () => void; held: boolean; clearHeld: () => void } {
  const sentAt = useRef(-Infinity);
  const sentText = useRef("");
  const [held, setHeld] = useState(false);
  const send = useCallback(() => {
    const words = draft.trim();
    if (!words) return;
    if (Date.now() - sentAt.current < STOP_ARMS_MS) {
      if (words !== sentText.current) setHeld(true);
      return;
    }
    sentAt.current = Date.now();
    sentText.current = words;
    setHeld(false);
    onSend();
  }, [draft, onSend]);
  const stop = useCallback(() => {
    if (Date.now() - sentAt.current < STOP_ARMS_MS) return;
    onStop();
  }, [onStop]);
  const clearHeld = useCallback(() => setHeld(false), []);
  return { send, stop, held, clearHeld };
}

/** A TOAST NEVER STANDS ON THE BOX. A phone's toasts sit just above the tab bar (`Toast.tsx`'s stack), which is where the box's row of mode, model and Send is,
 *  so a toast there took the tap meant for Send. While the box is drawn it says how far its top, with the line floating over it, is from the window's bottom
 *  (`--toast-floor` on the root), and the stack stands at least that high. Measured again when the box, that line or the column it stands in changes size,
 *  which is also how it hears the box move and the window turn. It says nothing while a held decision's Undo is up: the room then draws a band under the box
 *  for that toast (`--hold-h`, `UndoToast.tsx`), and the stack stays in the band. Nor does a box that is not drawn (a phone's list, where the conversation
 *  column is hidden): its zero box would put the stack off the top of the screen. */
function useToastFloor(box: RefObject<HTMLDivElement | null>, float: RefObject<HTMLDivElement | null>): void {
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const root = document.documentElement;
    const place = () => {
      const drawn = el.getBoundingClientRect();
      if (!drawn.height || root.style.getPropertyValue("--hold-h")) { root.style.removeProperty("--toast-floor"); return; }
      const top = Math.min(drawn.top, float.current?.getBoundingClientRect().top ?? Infinity);
      root.style.setProperty("--toast-floor", `${Math.max(0, Math.round(root.clientHeight - top))}px`);
    };
    place();
    const watch = new ResizeObserver(place);
    for (const target of [el, el.parentElement, float.current]) if (target) watch.observe(target);
    window.addEventListener("resize", place);
    return () => { watch.disconnect(); window.removeEventListener("resize", place); root.style.removeProperty("--toast-floor"); };
  }, [box, float]);
}

/** WHERE THE RUN STANDS, in one word the owner can see from anywhere in the thread: working, waiting for them, or over. Nothing before
 *  anything has run here. */
export type RunState = "working" | "waiting" | "done" | "stopped" | "failed";

const RUN_WORDS: Record<RunState, { words: string; dot: string }> = {
  working: { words: "Working", dot: "working-pulse bg-brand" },
  waiting: { words: "Waiting for you", dot: "bg-signal-solid" },
  done: { words: "Done", dot: "bg-here" },
  stopped: { words: "Stopped", dot: "bg-fg-dimmer" },
  failed: { words: "Did not finish", dot: "bg-stop" },
};

/** The run's state, as a quiet pill above the box. Changes only when the run's state does: it never moves per token. */
export function RunStatePill({ state }: { state: RunState }) {
  const { words, dot } = RUN_WORDS[state];
  return (
    <p role="status" data-testid="run-state" data-state={state}
      className="m-0 inline-flex h-7 items-center gap-2 rounded-full border border-line bg-surface px-3 text-meta font-medium text-fg-dim shadow-sm">
      <span aria-hidden="true" className={`inline-block size-2 rounded-full ${dot}`} />
      {words}
    </p>
  );
}

/** A pause no card asks for, in one line with the way to fix it. A pause with no row here (`needs_you`, or one added later) is still said, as waiting on the owner. */
const PAUSED_WORDS: Record<string, { words: string; link: string; to: (trace: string) => string }> = {
  needs_key: { words: "Stopped: a key it needs has gone.", link: "Add it in the Vault", to: () => "/vault" },
  needs_you: { words: "Stopped and waiting on you.", link: "Open the run", to: (trace) => `/chat/run/${encodeURIComponent(trace)}` },
};

/** What the first Esc says, where the run's state pill stands: floating, so the box never moves for it. */
function EscAgain({ interrupt }: { interrupt: boolean }) {
  return (
    <p role="status" data-testid="esc-again"
      className="m-0 inline-flex h-7 items-center gap-1.5 rounded-full border border-line-hi bg-surface px-3 text-meta font-medium text-fg shadow-sm">
      Press <Kbd>Esc</Kbd> again to {interrupt ? "interrupt" : "stop"}
    </p>
  );
}

export function Composer({
  draft, onDraft, onSend, onStop, busy, stopping = false,
  pinned, onJumpToLatest, runState = null, pending = 0, notDelivered = false, stoppedEarly = false, mode = "accept_edits", onMode, started = false, focusToken = 0,
  pick = null, cardWaits = false, denied = false, pausedFor = null, scope = null, escArmed = false, sheet = null,
  images = [], onImages, onRemoveImage, imageNote = null,
}: {
  draft: string;
  onDraft: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  busy: boolean;
  stopping?: boolean;
  pinned: boolean;
  onJumpToLatest: () => void;
  /** Where this conversation's run stands, floated above the box while the reader is away from the bottom (at the bottom the thread draws it under its last
   *  line, `Thread.tsx`); nothing when nothing has run here. */
  runState?: RunState | null;
  /** How many messages the owner has sent this run that it has not read yet. While there is one the round control reads Interrupt, and pressing it (or Esc) cuts the current
   *  step and the run carries on with the message; with none it is Stop. */
  pending?: number;
  /** A message was held back because the run is not answering (its stream dropped): it stays in the box, and this says why and what to do. */
  notDelivered?: boolean;
  /** A Stop landed before the server took the message, and its words are back in the box. */
  stoppedEarly?: boolean;
  /** The conversation's mode: the segmented control under the text shows it and the foot says what it asks for. */
  mode?: PermissionMode;
  /** Changes the mode. Left out, the control is not drawn (a box with no conversation to hold a mode). */
  onMode?: (mode: PermissionMode) => void;
  /** The conversation has something said in it, so the box is a reply: the prototype's words rather than a first question's. */
  started?: boolean;
  /** Bumped to put the caret in the box ("Change…" on the plan card). */
  focusToken?: number;
  /** The conversation's model pill, drawn beside the send control. */
  pick?: ReactNode;
  /** A card or a plan in this conversation waits for the owner: a message sent now closes it (`core/security/supersede.supersede_held_runs`), and the box says so
   *  before it happens and not after. */
  cardWaits?: boolean;
  /** The card waiting was denied and its run is still paused: the foot says that, not that a card waits for a yes. */
  denied?: boolean;
  /** The run is paused for something no card asks (`needs_key`, `needs_you`): which, and its trace for the link. */
  pausedFor?: { why: string; trace: string } | null;
  /** Which plugins this chat uses, one line in the foot beside what the mode asks for (`PluginsHere.tsx`); a phone, which has no foot, has it in the mode sheet. */
  scope?: ReactNode;
  /** One Esc was pressed while the run works: the next one stops it, and the page says so (`useEscapeStops`). */
  escArmed?: boolean;
  /** The approval sheet (`ApprovalSheet.tsx`), between the thread and the box: what floats above the box floats above it too, never over a card. */
  sheet?: ReactNode;
  /** The images going with the next message (`Attach.tsx`), drawn small in the box; `onImages` takes picked or pasted files, and left out the box takes none. */
  images?: string[];
  onImages?: (files: File[]) => void;
  onRemoveImage?: (index: number) => void;
  /** Why the images cannot go as they are (a model that takes none, a run going), said before the send and not after. */
  imageNote?: string | null;
}) {
  const { registerComposer } = useTurnStore();
  const armed = useArmedStop(draft, onSend, onStop);
  /* THE MODEL PILL IS DRAWN ON A PHONE TOO (it is a short name and a chevron, and opens the menu as a sheet): the owner picks the model (invariant 6), and a phone that cannot see or change it
     breaks that. The prototype hid it at the phone line, which is not accepted. */
  useEffect(registerComposer, [registerComposer]);
  const box = useRef<HTMLDivElement>(null);
  const float = useRef<HTMLDivElement>(null);
  useToastFloor(box, float);
  return (
    <div ref={box} className="relative shrink-0">
      {/* FLOATING OVER THE THREAD, NEVER IN THE FLOW, AND ONLY WHILE THE READER IS AWAY FROM THE BOTTOM: the button used to push the box down when it came
          and pull it up when it went, so the thread's height changed under the reader at the moment they left the bottom and again when they came back.
          At the bottom the run's state is the thread's own last line (`Thread.tsx`, `ThreadEnd`): floated there it covered the receipt or a card's edge. */}
      {/* ON A BAND OF ITS OWN: drawn straight over the thread, the pill sat on an answer's words and the button on "Left this machine",
          and over a card's Details. The band is the page's own colour under them, fading out above, so what they stand on reads as the thread's floor and
          not as text with a chip on it; the reader scrolls a line out from under it, and at the bottom (where neither is drawn) there is no band. */}
      <div ref={float} data-testid="composer-float" data-band={!pinned || escArmed ? "true" : undefined}
        className={`pointer-events-none absolute inset-x-0 bottom-full ${!pinned || escArmed ? "bg-[linear-gradient(to_top,var(--bg)_62%,transparent)] pt-4" : ""}`}>
        <div className="mx-auto flex w-full max-w-thread items-center justify-between gap-2 px-4 pb-1">
        <span className="pointer-events-auto">
          {escArmed ? <EscAgain interrupt={pending > 0} /> : runState && !pinned ? <RunStatePill state={runState} /> : null}
        </span>
        {!pinned ? (
          <span className="pointer-events-auto"><Button onClick={onJumpToLatest}>↓ jump to latest</Button></span>
        ) : null}
        </div>
      </div>
      {sheet}
      {/* SHIFT+TAB FROM THE MESSAGE BOX GOES TO A WAITING CARD (m18), the card itself and not its last button: the sheet is drawn just above the box. A forward Tab is
          the page's own, so the mode buttons and Send after the box stay reachable. */}
      <div onKeyDown={(e) => {
        const card = box.current?.querySelector<HTMLElement>("[data-testid='approval-sheet'] [data-testid='approval-card'], [data-testid='approval-sheet-show']");
        if (e.key !== "Tab" || !e.shiftKey || !card || (e.target as HTMLElement).tagName !== "TEXTAREA") return;
        e.preventDefault();
        card.focus();
      }} className="px-4 pt-3 pb-5 max-nav:pt-2 max-nav:pb-2 bg-[linear-gradient(to_top,var(--bg)_70%,transparent)]">
      <div className="mx-auto w-full max-w-thread">
        <AskBox label="message" sendLabel="send" value={draft} onChange={(text) => { armed.clearHeld(); onDraft(text); }} onSend={armed.send}
          placeholder={stopping ? (pending > 0 ? "Interrupting…" : "Stopping…")
            : busy ? "Add something while it works"
            : started ? "Reply, or ask a follow-up" : `Ask ${assistantName()}, or tell it to do something`}
          focusToken={focusToken} onPasteImages={onImages}
          tools={onImages ? <><AttachButton onFiles={onImages} />{pick}</> : pick}
          lead={images.length ? <Thumbs srcs={images} onRemove={onRemoveImage} /> : undefined}
          /* WHILE A RUN GOES A PHONE'S ROW GIVES THE MODE'S PLACE TO STOP AND SEND: the next message's mode waits for the answer. The row keeps its height, so nothing moves. */
          bar={onMode ? <div data-testid="mode-bar" className={busy ? "max-nav:hidden" : undefined}><ModeSeg mode={mode} onMode={onMode} note={scope} /></div> : undefined}
          busy={busy} stopping={stopping} onStop={armed.stop}
          stopLabel={pending > 0 ? "interrupt and read my message" : "stop this run"}
          stopWord={pending > 0 ? "Interrupt" : "Stop"} stopHint={pending > 0 ? "Esc twice interrupts" : "Esc twice stops"}
          stoppingWord={pending > 0 ? "Interrupting…" : "Stopping…"}
          stopTitle={stopping ? "cutting what is running"
            : pending > 0 ? "cut the current step and read my message now (Esc twice)" : "stop this run and everything it started (Esc twice)"} />
        {/* NOT ON A PHONE: three lines there of a screen the words being read need, and the same words are the mode sheet's (`ModeSheet`). Never only while
            a run goes either: a box that loses a line when a run starts and gets it back when it ends moves the thread twice a turn. */}
        <div data-testid="composer-foot" className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1.5 text-meta text-fg-dimmer max-nav:hidden">
          <span>{MODE_SCOPE[mode]}</span>
          {scope}
          <span><Kbd>⏎</Kbd> send</span>
        </div>
        {cardWaits ? (
          <p role="status" data-testid="card-waits" className="m-0 mt-1.5 text-center text-meta text-signal">
            {denied ? STUCK.foot : "A card is waiting for you. Sending a message closes it, and what it held will not run."}
          </p>
        ) : null}
        {pausedFor ? (() => {
          const said = PAUSED_WORDS[pausedFor.why] ?? PAUSED_WORDS.needs_you!;
          return (
            <p role="status" data-testid="paused-for" className="m-0 mt-1.5 text-center text-meta text-signal">
              {said.words} <Link to={said.to(pausedFor.trace)} className="underline">{said.link}</Link>
            </p>
          );
        })() : null}
        {imageNote ? (
          <p role="status" data-testid="image-note" className="m-0 mt-1.5 text-center text-meta text-signal">{imageNote}</p>
        ) : null}
        {armed.held ? (
          <p role="status" data-testid="not-sent-yet" className="m-0 mt-1.5 text-center text-meta text-signal">
            Not sent yet: that press came right after the last send. Press Enter again to send it.
          </p>
        ) : null}
        {stoppedEarly ? (
          <p role="status" data-testid="stopped-early" className="m-0 mt-1.5 text-center text-meta text-fg-dim">
            Stopped before it started — your message is back in the box.
          </p>
        ) : null}
        {notDelivered ? (
          <p role="status" data-testid="not-delivered" className="m-0 mt-1.5 text-center text-meta text-signal">
            Not delivered yet: the agent is not responding. Stop it to send this now.
          </p>
        ) : null}
      </div>
      </div>
    </div>
  );
}
