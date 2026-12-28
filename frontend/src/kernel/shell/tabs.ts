/* One TabDef -> one SubNavItem. The bar a room puts under its heading is READ from the
 * registry instead of being retyped beside it.
 *
 * `index` IS A FLAG AND THE PREDICATE IS SYNTHESISED HERE, once. A boolean survives
 * `JSON.stringify` and a closure does not, which is the whole reason `contract/manifest.ts`
 * may hold the tab list at all: a manifest with a function in it is a manifest no
 * contributed surface can declare and no test can compare.
 *
 * THE RULE: an `index` tab is on when the pathname IS the parent's path, or when no SIBLING
 * tab's path is a prefix of the pathname. The second half is what makes it more than
 * `p === parent`: a deeper URL claimed by a sibling tab keeps the index tab dark, and it does
 * so without this file knowing that sibling exists.
 *
 * The index tab excludes ITSELF from that sibling scan, and that is not a tidiness detail:
 * an index tab's path is the parent's path, so it is a prefix of every route in the room.
 * Counting it would make the index tab permanently off, everywhere, on a bar that still
 * looked right in a screenshot of the room's landing page.
 */
import { useStream } from "../lib/stream";
import type { SubNavItem } from "../ui/SubNav";
import { VIEWS } from "../../surfaces";

/** Is `path` this pathname, or an ancestor of it — the SAME test `ui/SubNav.tsx` applies
 *  when an item declares no `match`. One spelling, so a synthesised predicate and the
 *  default one cannot disagree about what "on" means. */
function covers(path: string, pathname: string): boolean {
  return pathname === path || pathname.startsWith(path + "/");
}

/** The registry's tabs for one view, as the bar wants them.
 *
 *  BY VIEW ID rather than by handing in the array, because the id is the thing that does
 *  not move (`surfaces/index.ts` opens with why) and a call site that passes its own array is
 *  a call site one edit away from being a fourth hand-rolled list. A view with no `tabs`
 *  yields an empty array; `ui/SubNav.tsx` renders an empty bar rather than throwing, so a
 *  mistyped id is a missing bar and not a blank screen.
 *
 *  A hook because of `badge`: the manifest names a COUNT KEY (`"proposals"`), and the
 *  number behind it arrives on the live stream. The alternative — every caller threading
 *  `counts` down from its own `useStream` — is how the rail and the tab bar would come to
 *  show two different pending totals on one screen. */
export function useTabs(viewId: string | undefined): SubNavItem[] {
  const { counts } = useStream();
  const view = VIEWS.find((v) => v.id === viewId);
  const tabs = view?.tabs ?? [];
  /* HIDDEN TABS ARE IN THE SCAN AND NOT IN THE BAR. They have to be in the scan or the
     index tab lights over an address a sibling owns, which is the whole reason `owns` and
     `hidden` exist; they must not be in the bar or the room draws a seventh reading the
     design does not have. */
  return tabs.filter((tab) => !tab.hidden).map((tab) => ({
    id: tab.id,
    label: tab.title,
    to: tab.path,
    hint: tab.blurb,
    icon: tab.icon,
    badge: tab.badge ? Number(counts[tab.badge] || 0) : undefined,
    match: tab.index
      ? (pathname: string) => pathname === view!.path
        || !tabs.some((other) => other !== tab && claims(other, pathname))
      : (pathname: string) => claims(tab, pathname),
  }));
}

/** Does this tab answer for this pathname — the SAME test `ui/SubNav.tsx` applies when an
 *  item declares no `match`, and the same one the index tab's sibling scan runs. Hidden
 *  tabs are in that scan, which is what darks the index tab over a surface the room owns
 *  and the bar does not name. */
function claims(tab: { path: string }, pathname: string): boolean {
  return covers(tab.path, pathname);
}
