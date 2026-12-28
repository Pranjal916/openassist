/* The ask box: a rounded surface holding a textarea that grows to its ceiling and a round Send. Enter sends,
 * Shift+Enter is a new line, and a key pressed while an input method is composing is left alone. What a send
 * does is the caller's, and so are the words: Today draws it above its sections and a send there opens a new chat;
 * Chat draws it as its composer.
 *
 * TWO WAYS TO HOLD THE TEXT. Alone, the box holds it and clears it on a send. Given `value` and `onChange`, the
 * caller holds it (Chat seeds it, prefills it and gives it back when a chat could not be started) and clears it
 * itself. A caller that can end a run gives `onStop`: while it is `busy` Send gives way to Stop, a neutral line
 * button (`--stop` means refused or failed, which ending a run is not), and ⌘/Ctrl+Enter stops too, because there is
 * never a moment when both are meant. */
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "./Icon";

const ROUND = "grid size-9 max-nav:size-11 shrink-0 cursor-pointer place-items-center rounded-full border-0 "
  + "disabled:cursor-default";

export function AskBox({ label, placeholder, sendLabel, onSend, tools, lead, bar, value, onChange, focusToken = 0,
                        busy = false, stopping = false, onStop, stopLabel = "stop", stopTitle, stopWord = "Stop",
                        stopHint = "Esc twice stops", stoppingWord = "Stopping…", onPasteImages }: {
  label: string; placeholder: string; sendLabel: string;
  onSend: (text: string) => void;
  /** Controls beside Send, such as the model chip. With a `bar` they share its row and shrink to fit it; without one they wrap under the text on a phone when there is no room. */
  tools?: ReactNode;
  /** A row of its own inside the box, under the text: Chat's model pill on a phone, where the row beside Send has no room for it. */
  lead?: ReactNode;
  /** The prototype's bar: given, the text takes a row of its own and `bar` stands at the left of the row under it,
   *  level with `tools` and Send at the right (Chat's Ask, Plan and Act). */
  bar?: ReactNode;
  /** The caller holds the text: set both. */
  value?: string;
  onChange?: (text: string) => void;
  /** Bumped to put the caret in the box. */
  focusToken?: number;
  /** A run is going and this box can end it: Send gives way to Stop. */
  busy?: boolean;
  /** Stop has been asked for and the run has not ended yet. */
  stopping?: boolean;
  onStop?: () => void;
  stopLabel?: string;
  stopTitle?: string;
  /** The control's visible word, `Interrupt` while a message is waiting to be read (the same press, and the next run carries on with it). */
  stopWord?: string;
  /** What a screen reader is told Esc does, and the control's word once it is pressed. */
  stopHint?: string;
  stoppingWord?: string;
  /** Given, a paste that carries images hands them here and puts nothing in the text; a paste of words alone is the box's. */
  onPasteImages?: (files: File[]) => void;
}) {
  const [own, setOwn] = useState("");
  const text = value ?? own;
  const area = useRef<HTMLTextAreaElement>(null);
  const hint = useId();
  /* The box is as tall as its text, up to the ceiling `max-h-48` sets, past which it scrolls. It is measured
     again when its width changes (a column that settles after the first paint, a window resized), because the
     same words wrap at another width. */
  const fit = () => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  };
  useLayoutEffect(fit, [text]);
  useEffect(() => {
    const el = area.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let width = el.clientWidth;
    const watch = new ResizeObserver(() => {
      if (el.clientWidth !== width) { width = el.clientWidth; fit(); }
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  useEffect(() => { if (focusToken) area.current?.focus(); }, [focusToken]);
  const ready = text.trim().length > 0;
  const stoppable = busy && onStop !== undefined;
  const send = () => {
    if (!ready) return;
    onSend(text.trim());
    if (value === undefined) setOwn("");
  };
  const controls = (
    <div className="ml-auto flex min-w-0 items-center gap-1.5">
      {tools}
      {stoppable ? (
        <button type="button" onClick={onStop} disabled={stopping} aria-label={stopLabel} title={stopTitle}
          aria-keyshortcuts="Escape"
          className="inline-flex h-9 max-nav:h-11 shrink-0 cursor-pointer items-center gap-1.5 rounded-pill border
                     border-line-hi bg-surface px-3.5 max-nav:px-3 text-ui font-medium text-fg hover:enabled:bg-surface-2
                     active:enabled:bg-surface-3 disabled:cursor-default disabled:opacity-60">
          {/* No glyph once Stop has been pressed: the button is a status then, and its wider words must still fit
              the row on a phone beside the modes, or the box jumps at the one moment the owner is watching it. */}
          {stopping ? null : <Icon name="stop" size={14} />}{stopping ? stoppingWord : stopWord}
        </button>
      ) : (
        <button type="submit" disabled={!ready} aria-label={sendLabel}
          className={`${ROUND} bg-brand text-brand-ink hover:enabled:bg-brand-2 active:enabled:bg-brand-2
                      disabled:bg-surface-3 disabled:text-fg-dimmer`}>
          <Icon name="arrow-up" size={18} />
        </button>
      )}
      {/* SEND STAYS NEXT TO STOP WHILE THERE ARE WORDS IN THE BOX. A run is going and the owner is steering it: on a phone there is no Enter to press and Stop was the only button, so
          the words could not be sent. Sending to a run that is being stopped would be read by nobody, so it waits for the stop. */}
      {stoppable && ready && !stopping ? (
        <button type="submit" aria-label={sendLabel} title="send this to the run (Enter)"
          className={`${ROUND} bg-brand text-brand-ink hover:enabled:bg-brand-2 active:enabled:bg-brand-2`}>
          <Icon name="arrow-up" size={18} />
        </button>
      ) : null}
    </div>
  );
  return (
    <form onSubmit={(e) => { e.preventDefault(); send(); }}
      className="flex flex-wrap items-end gap-x-2.5 gap-y-1 rounded-xl bg-surface py-2.5 pr-2.5 pl-[1.125rem]
                 [box-shadow:var(--elev-2)] focus-within:outline-2 focus-within:outline-offset-2
                 focus-within:outline-brand focus-within:outline-solid">
      <textarea ref={area} rows={1} value={text} aria-label={label} placeholder={placeholder}
        aria-describedby={stoppable ? hint : undefined}
        onChange={(e) => (onChange ? onChange(e.target.value) : setOwn(e.target.value))}
        onPaste={onPasteImages ? (e) => {
          const files = Array.from(e.clipboardData?.files ?? []).filter((file) => file.type.startsWith("image/"));
          if (!files.length) return;
          e.preventDefault();
          onPasteImages(files);
        } : undefined}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
          e.preventDefault();
          if (stoppable && (e.metaKey || e.ctrlKey)) { onStop(); return; }
          send();
        }}
        className={`ask-area min-h-6 max-h-48 min-w-0 resize-none border-0 bg-transparent py-[0.5625rem]
                    text-lead text-fg outline-none placeholder:text-fg-dimmer focus-visible:outline-none
                    ${bar ? "basis-full" : "flex-[1_1_10rem]"}`} />
      {stoppable ? <span id={hint} className="sr-only">{stopHint}</span> : null}
      {lead ? <div className="basis-full min-w-0">{lead}</div> : null}
      {/* THE BAR AND THE CONTROLS ARE ONE ROW THAT NEVER WRAPS: the model pill gives way (it truncates) rather than taking a line of its own, so the box is the same
          height at every width and while a run goes (a pill that wrapped on a phone made the box grow and shrink with every run). */}
      {bar ? (
        <div data-testid="ask-row" className="flex basis-full min-w-0 items-center gap-2.5">
          <div className="shrink-0">{bar}</div>
          {controls}
        </div>
      ) : controls}
    </form>
  );
}
