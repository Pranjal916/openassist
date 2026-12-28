/* Sign out of this browser: what this tab cached of the owner's data is dropped FIRST (a failed call must not leave it), then `POST /logout`
 * ends the session on the server (`core/security/signedout.py`: a copy of the cookie is refused from then on) and clears the cookie, and the
 * browser leaves for `/app`, the door's sign-in page. A full load, not a router move: the sign-in page is the door's, not this bundle's, and
 * leaving the page is what empties every in-memory read. What stays is this browser's look (theme, single-key shortcuts), which is not the
 * owner's data.
 *
 * A PAGE THE BROWSER RESTORES FROM ITS BACK-FORWARD CACHE is not asked again by the server, so Back after signing out could show the owner's
 * last screen (Safari; the shell is `no-store`, which keeps Chrome from caching it). `guardRestoredPages` reloads such a page, and the door
 * answers the reload with the sign-in page when the session is gone. */
import { api } from "./api";

/** The keys that hold the owner's data in this browser: the live stream's last snapshot, folded chats and the spaces note. */
const CACHED = ["openassist:stream-snapshot", "openassist.chats.folded", "openassist.spaces.areas-open-note"];

export function forgetCached(): void {
  try {
    CACHED.forEach((key) => window.localStorage.removeItem(key));
    window.sessionStorage.clear();
  } catch { /* storage that cannot be read holds nothing to clear */ }
}

/** Resolves only when the sign-out failed (with the reason); on success the page is already leaving. */
export async function signOut(go: (to: string) => void = (to) => window.location.assign(to)): Promise<void> {
  forgetCached();
  await api("/logout", { method: "POST" });
  go("/app");
}

/** Reload a page the browser brought back from its back-forward cache, so the session is checked again. Installed once, at boot. */
export function guardRestoredPages(reload: () => void = () => window.location.reload()): () => void {
  const check = (event: PageTransitionEvent) => { if (event.persisted) reload(); };
  window.addEventListener("pageshow", check);
  return () => window.removeEventListener("pageshow", check);
}
