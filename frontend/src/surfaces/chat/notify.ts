/* THE NOTICE THAT REACHES THE OWNER WHEN THIS TAB IS NOT WHAT HE IS LOOKING AT: a browser
 * `Notification` when a background task's row lands — its report, or the card it now waits on.
 * The server has no push channel yet (`core/loop/nudge.py` answers `NO_CHANNEL`), so this is the
 * one way a task that finishes while the tab is hidden gets said out loud.
 *
 * PERMISSION IS ASKED ONLY FROM A CLICK — the Watch control, or the one-time offer under a turn's
 * helpers (`NotifyOffer.tsx`) — never on load. A prompt nobody asked for is the one most people refuse for good, and
 * a browser may drop one that no gesture started.
 *
 * SHOWN ONLY WHILE THE TAB IS HIDDEN, and only for a row that arrived after the conversation was
 * read once: a notice about the screen being read, or about last night's reports on the way in,
 * is noise. The text says which task and what it wants, never what it found — a report is page
 * text, and an OS notice is read on a lock screen.
 */
import { useEffect, useRef } from "react";

import type { Message, SessionDetail } from "../../kernel/lib/turntypes";

import { isParked } from "../../kernel/lib/parked";
import { notifySupported, tellIfAway } from "../../kernel/lib/notify";
import { reportParts, statusWords } from "./subagentwords";

/* The notice itself is the kernel's (`kernel/lib/notify.ts`): the shell says a background result out loud on any page (`BackgroundNotices.tsx`). */
export { notifySupported, tellIfAway };

/** The owner has answered the browser's question, either way — or it cannot be asked. */
export function permissionDecided(): boolean {
  return !notifySupported() || Notification.permission !== "default";
}

/* THE ANSWER IS READ, NEVER KEPT. Every place that shows the offer subscribes here and re-reads
 * `Notification.permission` when told: a copy taken at mount goes stale the moment the owner
 * answers from another offer, the Watch control, or the browser's own site settings. */
const permissionListeners = new Set<() => void>();
let watchingTheBrowser = false;

function permissionChanged() {
  permissionListeners.forEach((listener) => listener());
}

/** The browser's own record of the answer, where it has one, so a change made in its site
 *  settings reaches every offer too. Without the Permissions API only a click here re-reads. */
function watchTheBrowser() {
  if (watchingTheBrowser) return;
  watchingTheBrowser = true;
  const permissions = typeof navigator !== "undefined" ? navigator.permissions : undefined;
  if (!permissions?.query) return;
  permissions.query({ name: "notifications" as PermissionName })
    .then((status) => status.addEventListener("change", permissionChanged))
    .catch(() => { /* a browser that will not say is read again on the next click */ });
}

/** `useSyncExternalStore`'s subscribe for `permissionDecided`. */
export function subscribeToPermission(listener: () => void): () => void {
  watchTheBrowser();
  permissionListeners.add(listener);
  return () => { permissionListeners.delete(listener); };
}

/** Ask, once. Call from a click handler and nowhere else (see the header). */
export async function askToNotify(): Promise<void> {
  if (permissionDecided()) return;
  try {
    await Notification.requestPermission();
  } catch {
    /* a browser that will not ask is a browser that will not notify; nothing to undo */
  } finally {
    permissionChanged();
  }
}

function noticeFor(row: Message): [string, string] {
  const parts = reportParts(row.content);
  const status = parts.status || row.status || "";
  const title = `Background · ${parts.title || "a task"}`;
  return isParked(status)
    ? [title, "It is waiting for your OK in the conversation."]
    : [title, `${statusWords(status)} — its report is in the conversation.`];
}

/** Watch one conversation's rows and tell the owner about each background-task row that lands
 *  after it was first read. Keyed by the conversation the DATA belongs to, not the URL: a
 *  loader keeps the last conversation's rows on screen while the next one loads, and reading
 *  those as the new one's would announce every old report in it. Every branch is watched
 *  (`tree`), since a report lands on its own branch's tip whichever one is on screen. */
export function useReportNotices(detail: SessionDetail | null | undefined): void {
  const seen = useRef<{ id: string; rows: Set<number> } | null>(null);
  const id = detail?.id;
  const rows = detail?.tree ?? detail?.messages;
  useEffect(() => {
    if (!id || !rows) return;
    const reports = rows.filter((row) => row.kind === "subagent");
    if (!seen.current || seen.current.id !== id) {
      seen.current = { id, rows: new Set(reports.map((row) => row.id)) };
      return;
    }
    for (const row of reports) {
      if (seen.current.rows.has(row.id)) continue;
      seen.current.rows.add(row.id);
      const [title, body] = noticeFor(row);
      tellIfAway(title, body, `subagent-${row.id}`);
    }
  }, [id, rows]);
}
