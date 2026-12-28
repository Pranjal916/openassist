/* A BACKGROUND TASK'S RESULT, WHEREVER THE OWNER IS. A task a chat hands off ends with its report in that chat, and an owner who had
 * left the chat heard nothing: no line on Today, no mark on the chat, no notice. A result is UNSEEN until its chat is on screen after the task ended:
 * Today lists the unseen ones, the chat's row in the Chats pane carries a dot, and the shell says each new one out loud through the browser's notice
 * when the tab is hidden and the owner said yes to notices (`kernel/shell/BackgroundNotices.tsx`).
 *
 * SEEN IS THIS BROWSER'S: when each chat was last on screen, kept in `localStorage` with every read and write in try/catch, as Today's own mark is. A
 * chat this browser never showed counts from the start of what the list carries, a day of ended tasks (`core/sessions/rail.TASKS_LINGER_MS`). The
 * mark is the later of this browser's clock and the conversation's own last word on the server's, so a clock behind the server's never leaves a
 * report it showed unseen. Read off the list the Chats pane reads (`GET /sessions`), whose rows carry each conversation's tasks: no route is added. */
import { useEffect, useMemo, useSyncExternalStore } from "react";

import { api } from "./api";
import { useRevision } from "./stream";
import type { SessionRow, Task } from "./turntypes";
import { answered, useResource } from "./useResource";

export const SEEN_KEY = "openassist.chat.seen-at";
/** The read the Chats pane makes: the conversations the owner spoke in, with the tasks each started. */
export const LIST = "/sessions?spoken_in=true&overhead=false";
/** How many chats the marks remember; the oldest go first. */
const KEEP = 200;
/** A task still at work, or waiting on the owner, has no result yet. */
const GOING = new Set(["queued", "running", "needs_approval", "needs_spec", "needs_key", "needs_you", "paused"]);

/** One result the owner has not seen: the task, and the conversation it reported to. */
export type Result = { session: string; chat: string; task: Task };

const listeners = new Set<() => void>();
let version = 0;

function readMarks(): Record<string, number> {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(SEEN_KEY) || "{}");
    return parsed && typeof parsed === "object" ? parsed as Record<string, number> : {};
  } catch {
    return {};
  }
}

/** When this browser last had `session` on screen, or 0 for never. */
export function seenAt(session: string): number {
  const at = Number(readMarks()[session]);
  return Number.isFinite(at) && at > 0 ? at : 0;
}

/** `session` is on screen: every result in it that ended by `at` is seen. */
export function markSeen(session: string, at: number = Date.now()): void {
  if (!session) return;
  const marks = readMarks();
  if ((marks[session] ?? 0) >= at) return;
  marks[session] = at;
  const kept = Object.entries(marks).sort((a, b) => b[1] - a[1]).slice(0, KEEP);
  try { window.localStorage.setItem(SEEN_KEY, JSON.stringify(Object.fromEntries(kept))); } catch { /* a browser that keeps nothing shows it again */ }
  version += 1;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  const fromAnotherTab = (event: StorageEvent) => { if (event.key === SEEN_KEY) { version += 1; listener(); } };
  listeners.add(listener);
  window.addEventListener("storage", fromAnotherTab);
  return () => { listeners.delete(listener); window.removeEventListener("storage", fromAnotherTab); };
}

/** Draws its caller again when a chat is marked seen, in this tab or another. */
export function useSeenMarks(): number {
  return useSyncExternalStore(subscribe, () => version, () => 0);
}

/** Whether `task` has a result: it ended, and waits on nobody. */
export const ended = (task: Task): boolean => task.ended != null && !task.waiting && !GOING.has(task.status);

/** The results in `rows` the owner has not seen, newest first. */
export function unseenResults(rows: readonly SessionRow[]): Result[] {
  const out: Result[] = [];
  for (const row of rows) {
    const since = seenAt(row.id);
    for (const task of row.tasks ?? []) {
      if (ended(task) && (task.ended ?? 0) > since) out.push({ session: row.id, chat: row.title || "", task });
    }
  }
  return out.sort((a, b) => (b.task.ended ?? 0) - (a.task.ended ?? 0));
}

/** The unseen results across the chats the list reads, read again when a run ends or the list moves; null until the first read answers. */
export function useBackgroundResults(): Result[] | null {
  const sessions = useRevision("sessions");
  const runs = useRevision("runs");
  const marks = useSeenMarks();
  const list = useResource<SessionRow[]>(() => api<SessionRow[]>(LIST), [sessions, runs]);
  const rows = answered(list);
  return useMemo(() => (Array.isArray(rows) ? unseenResults(rows) : null), [rows, marks]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** Marks `session` seen while it is on screen: when it opens, each time its thread is read again (`thread`, whose `updated_ms` is the server's last
 *  word in it), and when the tab comes back into view. A hidden tab marks nothing. */
export function useMarkSeen(session: string | undefined, thread: { updated_ms?: number } | null | undefined): void {
  useEffect(() => {
    if (!session) return undefined;
    const said = thread?.updated_ms ?? 0;
    const mark = () => { if (document.visibilityState !== "hidden") markSeen(session, Math.max(Date.now(), said)); };
    mark();
    document.addEventListener("visibilitychange", mark);
    return () => document.removeEventListener("visibilitychange", mark);
  }, [session, thread]);
}
