/* The way back out of a page you clicked into (the prototype's crumb: a chevron and the destination, in the page's own sans): a DETAIL page under a view (`/memory/note/9`,
 * `/chat/<session>`) goes up to that view's own index, and any other page goes up to the row
 * it names as `parent`.
 *
 * COMPUTED FROM THE ROUTE TABLE, not a prop each view remembers to pass: a view that
 * omits a `back` looks exactly like a page that has no parent. Every path either
 * resolves to a parent or is a top-level door — that invariant is code below, not a
 * sentence here.
 *
 * THE RULE: the arrow is a property of going up LEAVING the room, not of "not being a
 * door". A tab of the room you are in draws none — the bar says where you are and the
 * rail is the way out — and a deeper reading, one note or one document, still draws one,
 * because that is genuinely a level. The comment on `namesATabOf` below carries the
 * reasoning.
 *
 * NOT `navigate(-1)`. A history step is not a hierarchy step: arriving at a page from a
 * link in the briefing would send "back" to the briefing, so the same arrow on the same
 * page would mean something different depending on how you got there. This goes UP, which
 * is the only reading that survives a refresh, a bookmark, and a link someone sent you.
 */
import { Link } from "react-router-dom";

import { Icon } from "../ui/Icon";
import { viewOf } from "./nav";
import type { ViewDef } from "./routes";

/** A route that needs no arrow: a rail door, or the one page that is not inside one.
 *
 *  The rule: **a route that IS a top-level slot renders no back link.** The rail
 *  is the way out of a door, and an arrow above one is an arrow to somewhere sideways.
 *
 *  A READ of the row rather than a computation over two fields that could disagree. `home`
 *  is the exemption for the page that belongs to no slot; no row carries it today. */
function isTop(view: ViewDef): boolean {
  return view.door === true || view.home === true;
}

/** Does this pathname NAME one of the room's own tabs?
 *
 *  THE FRAME IS A FUNCTION OF THE ROOM, NEVER OF THE READING, and this is the predicate
 *  that makes it one: an arrow on a room's second tab that its first tab does not draw
 *  moves the heading on the click, and the frame is the part of an interface a person is
 *  supposed to stop seeing.
 *
 *  EXACT MATCH, and the near-misses are all worse. `covers`/`claims` in `tabs.ts`
 *  prefix-match, so a deeper reading under a tab would be read as the tab itself and lose
 *  the arrow it genuinely needs. `useTabs` filters `hidden`, and a hidden tab is still a
 *  tab — reached from a room that draws it somewhere other than a bar. And a `startsWith`
 *  on the room's own path would swallow every detail page in it.
 *
 *  BOTH SHAPES A TAB TAKES, because a guard on one leaves routes drawing an arrow. A tab is
 *  usually a sub-path of the room, which resolves to the room's own row; others are
 *  top-level rows naming the room as `parent`, and those reach this file down the last
 *  branch instead of the first. */
function namesATabOf(room: ViewDef | undefined, pathname: string): boolean {
  return (room?.tabs ?? []).some((tab) => tab.path === pathname);
}

export function parentOf(pathname: string, views: ViewDef[]):
    { to: string; label: string } | null {
  const view = viewOf(pathname, views);
  if (!view) return null;                     // a 404 has its own way home
  // A conversation's Watch page draws its own way back, to that conversation by name (the prototype's crumb).
  if (view.pane && /^\/chat\/[^/]+\/watch(\/|$)/.test(pathname)) return null;
  // A turn's trace and a whole conversation's draw their own way back, "Back to chat", above the title: to the conversation, not to the door.
  if (view.pane && /^\/chat\/(run\/[^/]+|[^/]+\/trace)(\/|$)/.test(pathname)) return null;
  // One run of a task draws its own way back, "Back to <the task>", above the title: to the task it belongs to, not to the list of tasks.
  if (/^\/tasks\/[^/]+\/runs\/[^/]+\/?$/.test(pathname)) return null;
  // An install's page draws its own way back: to the Marketplace it was added from, or to the plugin an update is of. Only the job knows which.
  if (/^\/plugins\/install\//.test(pathname)) return null;
  // One plugin's calls are the Log filtered, the prototype's `activity?p=` on the same page: the plugin select says which, and the Activity tabs are the way out.
  if (/^\/activity\/plugin\//.test(pathname)) return null;
  // How it works draws no crumb: the prototype's page opens on its own title, and Settings stays lit in the rail.
  if (view.id === "security") return null;
  // The door's index route paints this exact tab, so "up" would land on the content already
  // on screen. An arrow that leads where you are is not a way out; the tab bar says where
  // you are and the rail is the way back.
  if (pathname === view.indexAlias) return null;
  // I3: a route renders a back link only when going up LEAVES the room. A tab of the room
  // you are already standing in is not a level, so the arrow above it would point at the
  // bar below it. Read the room from both ends — the row this path resolves to, and the
  // row it declares as its parent — because a tab reaches this function by whichever of
  // those two it happens to be.
  const parent = views.find((v) => v.id === view.parent);
  if (namesATabOf(view, pathname) || namesATabOf(parent, pathname)) return null;
  // A room with a pane draws its list BESIDE the work, so one of its items (`/chat/<id>`, one
  // segment down) is not a level: an arrow up would lead to the list already on screen. Below the
  // pane's width the room draws its own way back to the list.
  if (view.pane && pathname.slice(view.path.length).split("/").filter(Boolean).length === 1) return null;
  if (view.listed && pathname !== view.path && !view.levels?.some((level) => { const rest = pathname.slice(view.path.length); return rest === level || rest.startsWith(`${level}/`); })) return null;
  // A page of a flow that led here goes back along the flow, not up to the door: `ups` names those sub-paths.
  const up = [...(view.ups ?? [])].sort((a, b) => b.at.length - a.at.length).find((u) => pathname === u.at || pathname.startsWith(`${u.at}/`));
  if (up) return { to: up.to, label: up.label };
  // Deeper than the door itself: up to the door.
  if (pathname !== view.path && view.path !== "/") {
    return { to: view.path, label: view.title };
  }
  // I2: a door has the rail, and needs nothing here.
  if (isTop(view)) return null;
  // EVERYTHING ELSE GOES UP TO THE ROW IT NAMES: a reading that is not one of its room's
  // own tabs is a level, and a level has a way up naming the surface it belongs to.
  //
  // DECLARED, NOT COMPUTED. Null here means what it means on a door, "you are at the top,
  // use the rail", so a page with no parent and no lit rail slot would have no arrow and no
  // lit door: a page you press the browser's back button on.
  return parent ? { to: parent.path, label: parent.title } : null;
}

export function BackLink({ pathname, views }: { pathname: string; views: ViewDef[] }) {
  const parent = parentOf(pathname, views);
  if (!parent) return null;
  return (
    /* NAMED "back to <slot>", not "<slot>". The visible word stays the destination — an
       arrow glyph beside a noun is how every product writes this — but the ACCESSIBLE name
       says which of the controls wearing that noun this is: a rail door and this arrow can
       both resolve to a link with the same name, a screen reader would announce two
       identical links with different destinations, and a driven journey asking for it gets
       whichever comes first in the DOM, which is the rail. `aria-label` on a link with text
       content REPLACES that text for assistive tech, so the visible label must be a
       substring of it or the two names disagree — "back to Memory" contains "Memory". */
    /* IT OWNS ITS OWN CLEARANCE, and the design's is ten pixels between the crumb and the title. */
    <Link to={parent.to} aria-label={`back to ${parent.label}`}
      className="no-underline inline-flex items-center gap-1 mb-2.5 self-start text-body text-fg-dim hover:text-fg max-nav:-mt-3 max-nav:-mb-0.5 max-nav:min-h-11">
      <Icon name="chevron-left" size={14} />
      {parent.label}
    </Link>
  );
}
