/* THE ONE-TIME OFFER TO BE TOLD WHEN A BACKGROUND TASK FINISHES WHILE THE OWNER IS AWAY, drawn under a turn's helper lines while any is going (`Helpers.tsx`).
 * The browser is asked from the click and only then (`notify.ts`). */
import { useSyncExternalStore } from "react";

import { askToNotify, permissionDecided, subscribeToPermission } from "./notify";

/** Gone for good once the browser has an answer either way: read from the browser on every render, never copied into state, so an answer given anywhere else
 *  takes it away here too. */
export function NotifyOffer() {
  const decided = useSyncExternalStore(subscribeToPermission, permissionDecided);
  if (decided) return null;
  return (
    <button type="button" data-testid="report-notify"
      onClick={() => { void askToNotify(); }}
      className="bg-transparent border-0 p-0 text-xs text-fg-dimmer hover:text-fg
                 cursor-pointer underline decoration-line-hi">
      tell me when a background task finishes while I am away
    </button>
  );
}
