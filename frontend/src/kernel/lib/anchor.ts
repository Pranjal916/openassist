/* An address can name a place on its page (`/settings/data#backup`, `/plugins/filesystem#plugin-files`): the page scrolls to the element whose id is `set-<name>`, or `<name>`, once it is drawn. A section
 * (`Section id="levers"`) and a row (`<Item id="set-export">`) carry that id, and the id is the address, so a link to it keeps working while the words around it change. */
import { useEffect } from "react";
import { useLocation } from "react-router-dom";

/** The element an address's `#name` points at, or null. */
export function anchored(hash: string): HTMLElement | null {
  const raw = hash.replace(/^#/, "");
  let name = raw;
  try { name = decodeURIComponent(raw); } catch { /* a malformed escape: use it as typed */ }
  return name ? document.getElementById(`set-${name}`) ?? document.getElementById(name) : null;
}

/** Scroll to the address's `#name` once `ready` (what it points at is drawn after the page's data arrives). */
export function useAnchor(ready: boolean): void {
  const { hash } = useLocation();
  useEffect(() => {
    if (ready && hash) anchored(hash)?.scrollIntoView?.({ block: "start" });
  }, [ready, hash]);
}
