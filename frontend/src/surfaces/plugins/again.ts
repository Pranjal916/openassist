/* Where Try again goes after an install or an update that did not start or did not reach its card: the page the owner came from, as they left it. The Marketplace hands the
 * install's page its own address in the navigation's state (`Marketplace.start`): its filter, its search words and what a typed source held (`?source=`, `?q=`, `?url=`, `?repo=`,
 * `?tag=`, `?sha256=`). An update's button hands its plugin's page (`Update.tsx`). The state survives a refresh and is only accepted when it is one of those shapes, never a link's
 * or the server's word. A link can pre-fill the Marketplace, and a pre-filled form still waits for the tap: nothing is posted until then. An install opened any other way (a card's
 * link, a typed address) has no state, and goes to the Marketplace. `/plugins/add` is the old address of the same page and lands on it (`Plugins.tsx`). */
import { useLocation } from "react-router-dom";

export const MARKET = "/plugins/marketplace";
/** The Marketplace, as the place an add comes back to. */
export const ADD = MARKET;
const OLD_ADD = "/plugins/add";
const PLUGIN_PAGE = /^\/plugins\/[a-z0-9][a-z0-9-]{0,63}$/;

const ours = (again: string) => [MARKET, OLD_ADD].some((page) => again === page || again.startsWith(`${page}?`)) || PLUGIN_PAGE.test(again);

export function useAgain(): string {
  const again = (useLocation().state as { again?: unknown } | null)?.again;
  return typeof again === "string" && ours(again) ? again : MARKET;
}

/** A plugin's own page, which a failed update comes back to. */
export const pageOf = (name: string) => `/plugins/${encodeURIComponent(name)}`;
