/* Google's consent opens in its own tab, and what happens there never reaches this one: the redirect
 * lands on the console in THAT tab. So a connector's card kept saying "not connected" until the
 * owner reloaded.
 *
 * The first time this tab is looked at again, `onReturn` runs once (the callers pass their status
 * reload). Not on every focus: a half-typed OAuth client lives in this tab, and a reload under it on
 * each return from Google's console would be a refetch the owner did not ask for.
 *
 * ONE PENDING PAIR OF LISTENERS: Connect pressed twice replaces the first wait with the second, so
 * the return reads once, not once per press.
 */
let pending: (() => void) | null = null;

export function openConsent(url: string, onReturn: () => void): void {
  pending?.();
  window.open(url, "_blank", "noopener");
  const stop = () => {
    window.removeEventListener("focus", back);
    document.removeEventListener("visibilitychange", back);
    if (pending === stop) pending = null;
  };
  const back = () => {
    if (document.visibilityState !== "visible") return;
    stop();
    onReturn();
  };
  pending = stop;
  window.addEventListener("focus", back);
  document.addEventListener("visibilitychange", back);
}
