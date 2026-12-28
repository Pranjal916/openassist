/* THE SHELL'S ONE LINE OF "DONE": what a press just did, said after the page that made it has gone (a chat deleted, a task deleted). A toast that a page draws is
 * lost with the page when the press navigates away, so a press that leaves its page says this instead, and the shell (`kernel/shell/SaidToast`) draws it. One line,
 * the newest; it is not a decision that can be undone (that is `decidehold`'s). */
import { useSyncExternalStore } from "react";

let line: { words: string; n: number } | null = null;
const listeners = new Set<() => void>();
let serial = 0;

/** Say it. The same words said twice are two toasts: each press gets its own. */
export function say(words: string): void {
  line = { words, n: ++serial };
  listeners.forEach((listener) => listener());
}

/** Take the line down (its time is up). */
export function unsay(n?: number): void {
  if (line && (n === undefined || line.n === n)) {
    line = null;
    listeners.forEach((listener) => listener());
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useSaid(): { words: string; n: number } | null {
  return useSyncExternalStore(subscribe, () => line, () => null);
}
