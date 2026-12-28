/* THE NOTICE A BACKGROUND RESULT EARNS ON ANY PAGE: a task a chat handed off ended while the owner was elsewhere, and its report
 * is in that chat. Said through the browser's notice (`kernel/lib/notify.ts`), so only while the tab is hidden and only once the owner said yes; the
 * page itself says it on Today and on the chat's row (`kernel/lib/backgroundResults.ts`).
 *
 * ONLY WHAT IS NEW: the results already unseen when the page loaded are not news, and each later one is said once. The chat on screen says its own
 * reports (`surfaces/chat/notify.ts`), so it is left out here. Draws nothing. A chunk of its own, as the tray is: no first-screen bytes. */
import { useEffect, useRef } from "react";
import { useLocation } from "react-router-dom";

import { useBackgroundResults, type Result } from "../lib/backgroundResults";
import { tellIfAway } from "../lib/notify";

/** The conversation an address shows, if it shows one (`/chat/<id>`, not New chat, a run or a trace page). */
export function chatOnScreen(pathname: string): string | null {
  const found = /^\/chat\/([^/?#]+)\/?$/.exec(pathname);
  return found && found[1] !== "new" ? decodeURIComponent(found[1]!) : null;
}

/** The words of one notice: which task and where its report is, never what it found. */
export function noticeOf({ chat, task }: Result): [string, string] {
  const where = chat ? `“${chat}”` : "its chat";
  const how = task.status === "ok" || task.status === "done" ? "Done" : task.status === "cancelled" || task.status === "stopped" ? "Stopped" : "It did not finish";
  return [`Background · ${task.title || "a task"}`, `${how}. Its report is in ${where}.`];
}

export default function BackgroundNotices() {
  const results = useBackgroundResults();
  const { pathname } = useLocation();
  const told = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!results) return;
    if (told.current === null) {
      told.current = new Set(results.map((result) => result.task.trace_id));
      return;
    }
    const open = chatOnScreen(pathname);
    for (const result of results) {
      if (told.current.has(result.task.trace_id)) continue;
      told.current.add(result.task.trace_id);
      if (result.session === open) continue;
      const [title, body] = noticeOf(result);
      tellIfAway(title, body, `task-${result.task.trace_id}`);
    }
  }, [results, pathname]);
  return null;
}
