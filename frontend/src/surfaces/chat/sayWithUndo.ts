/* THE TOAST A CARD IN THE THREAD CANNOT HOLD ITSELF. A refusal's second way out changes a setting and then sends the question again, which replaces the card that
 * was tapped; the words that say what changed, and the Undo that puts it back, must outlive it. Chat owns the toast (`Chat.tsx`) and a card asks through this, and
 * draws nothing of its own where there is no Chat to ask. */
import { createContext, useCallback, useContext, useEffect, useRef } from "react";

export type SayWithUndo = (message: string, undo: () => void) => void;

export const SayWithUndoContext = createContext<SayWithUndo | null>(null);

export function useSayWithUndo(): SayWithUndo | null {
  return useContext(SayWithUndoContext);
}

/** AN UNDO TAPPED WHILE A TURN RUNS WAITS FOR IT. "Turn off <plugin>'s write and send tools" changes a setting and asks again; an Undo that put the tools back while
 *  that re-ask was starting raced it, and the run read half of them: refused again, on a card that had lost its Turn-off button. So the Undo is held until the turn has ended, then
 *  runs (or runs when the page goes, if it never ended). The returned function says whether it held the Undo, so the page can say so. */
export function useUndoAfterTurn(busy: boolean): (undo: () => void) => boolean {
  const owed = useRef<(() => void) | null>(null);
  useEffect(() => {
    if (busy || !owed.current) return;
    const undo = owed.current;
    owed.current = null;
    undo();
  }, [busy]);
  useEffect(() => () => { owed.current?.(); }, []);
  return useCallback((undo) => {
    if (!busy) { undo(); return false; }
    owed.current = undo;
    return true;
  }, [busy]);
}
