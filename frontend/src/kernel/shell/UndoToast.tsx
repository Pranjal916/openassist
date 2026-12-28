/* THE UNDO TOAST: the shell's one toast for a decision that is still held (`lib/decidehold.ts`). It shows the newest hold, "Allowing once ·
 * <the call>" with an Undo button (present tense: until the server has the decision nothing is recorded, so the toast claims nothing); an Undo (or the key) takes that one back, and the toast then shows the one before it, as undo does.
 * It is mounted once in the shell, so it outlives the card and the page that made the tap.
 *
 * FOR A KEYBOARD AND A SCREEN READER: Undo is a real button in a status region (read out with the words), and ⌘Z or Ctrl+Z takes the
 * newest back from wherever focus is, since the card's own buttons are gone at the tap and the toast sits at the end of the page. The
 * chord is left alone in a text field, which keeps its own undo. The hold's clock waits while the pointer is over the toast or focus is in it; an Undo
 * that comes after the time ran out says "Already sent." */
import { useEffect } from "react";

import { HOLD_MS, undoHold, useHolds, waiting } from "../lib/decidehold";
import { say } from "../lib/said";
import { Shown } from "../ui/Shown";
import { Toast } from "../ui/Toast";

const noop = () => {};

/** What the toast takes of a phone's bottom while it is up (`--hold-h`, read by the room's padding in `App.tsx`): the toast sits over the page's end, so the last
 *  card's verbs must be able to scroll above it. The page's bottom is its own again when no hold is up. */
const TOAST_ROOM = "3.5rem";

export function UndoToast() {
  const held = useHolds().filter((one) => !one.posting);
  const top = held[held.length - 1];
  const id = top?.id;
  const up = id !== undefined;
  useEffect(() => {
    if (!up) return;
    document.documentElement.style.setProperty("--hold-h", TOAST_ROOM);
    return () => { document.documentElement.style.removeProperty("--hold-h"); };
  }, [up]);
  useEffect(() => {
    if (id === undefined) return;
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key.toLowerCase() !== "z" || !(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.isComposing || e.defaultPrevented
        || t?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t?.tagName ?? "")) return;
      e.preventDefault();
      undoHold();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [id]);
  if (!top) return null;
  const said = top.words.charAt(0).toUpperCase() + top.words.slice(1);
  return (
    <Toast key={top.id} message={said} onGone={noop} lasts={HOLD_MS} testId="undo-toast"
      onStay={(staying) => waiting(top.id, staying)}
      action={{ label: "Undo", run: () => { if (!undoHold(top.id)) say("Already sent."); }, keys: "Control+Z Meta+Z" }}>
      {top.what ? <>· <Shown text={top.what} /></> : null}
    </Toast>
  );
}
