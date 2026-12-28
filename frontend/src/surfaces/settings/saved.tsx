/* "Saved", said once, the same way for every setting that saves without a word of its own. A change is written the moment it is made, so the page says so on the
 * toast the memory page uses for "Persona saved": one line, with Undo while it is up. Undo writes the value back that the setting held a moment before and says "Put back."
 * (no Undo on that). A setting that already speaks (the mode new chats start in, the time zone, background tasks, the retention rows, the push topic, the setup
 * steps) is left to its own words, so a change never shows two toasts. */
import { useCallback, useRef, useState, type ReactNode } from "react";

import { api } from "../../kernel/lib/api";
import { Toast } from "../../kernel/ui/Toast";
import { errorText } from "../../kernel/ui/feedback";

import type { Save, Setting } from "./parts";

/** The settings that say what they did in their own words. */
export const SPOKEN = new Set([
  "setup.state", "ntfy.topic", "chat.mode", "subagents.slots", "assistant.tz", "retention.days", "retention.logs_days",
]);

type Note = { n: number; text: string; undo?: () => void };

/** The line to say, and the toast that draws it: render `toast` once in the page that calls this. */
export function useSaved(): { say: (text: string, undo?: () => void) => void; toast: ReactNode } {
  const [note, setNote] = useState<Note | null>(null);
  const serial = useRef(0);
  const say = useCallback((text: string, undo?: () => void) => setNote({ n: ++serial.current, text, undo }), []);
  const toast = note ? (
    <Toast key={note.n} message={note.text} onGone={() => setNote((now) => (now?.n === note.n ? null : now))}
      action={note.undo ? { label: "Undo", run: () => { setNote(null); note.undo!(); } } : undefined} />
  ) : null;
  return { say, toast };
}

/** A page's `save`: `PUT /settings`, the page read again, then "Saved." with Undo. It rejects as the write did, so each control still says its own refusal. */
export function useSave(reload: () => void, byKey: Map<string, Setting>): { save: Save; toast: ReactNode } {
  const { say, toast } = useSaved();
  const now = useRef(byKey);
  now.current = byKey;
  const put = (key: string, value: unknown) => api("/settings", { method: "PUT", body: { values: { [key]: value } } }).then(() => reload());
  const save: Save = (key, value, said) => {
    const was = now.current.get(key)?.value;
    return put(key, value).then(() => {
      if (SPOKEN.has(key)) return;
      const back = was === undefined ? undefined : () => {
        put(key, was).then(() => say("Put back.")).catch((e: unknown) => say(`Not put back: ${errorText(e)}`));
      };
      say(said ?? "Saved.", back);
    });
  };
  return { save, toast };
}
