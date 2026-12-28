/* THE BROWSER'S NOTICE, the one channel that reaches the owner when this tab is not what they are looking at: the server has no push channel yet
 * (`core/loop/nudge.py` answers `NO_CHANNEL`). Shown only while the tab is hidden and only once the owner said yes, which is asked from a click and
 * never on load (`surfaces/chat/notify.ts`). A notice says which task and what it wants, never what it found: a report is page text, and an OS
 * notice is read on a lock screen. */

export function notifySupported(): boolean {
  return typeof Notification !== "undefined";
}

/** Show a notice if, and only if, the tab is hidden and the owner said yes. */
export function tellIfAway(title: string, body: string, tag: string): boolean {
  if (!notifySupported() || Notification.permission !== "granted") return false;
  if (typeof document === "undefined" || !document.hidden) return false;
  try {
    new Notification(title, { body, tag });
    return true;
  } catch {
    return false;
  }
}
