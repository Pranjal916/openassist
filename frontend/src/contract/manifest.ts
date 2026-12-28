/* What a surface DECLARES about itself: the half of the view registry that is data. Everything the shell branches on lives here, so
 * a surface registers itself in one place. */
import type { IconName } from "./icons";
import type { SlotId } from ".";

/** Which count from the live stream's `counts` frame lights a door. Not a `LiveKind`: the counts and revisions frames have different keys. */
export type BadgeKey = string;

/** The list a room puts beside its work: a KIND, not a component (the shell owns the kind-to-component map, so no React here). A new
 *  kind lands with its component in `App.tsx` in the same commit, or the shell draws an empty column. `stub`: a list that says
 *  whether anything is RUNNING keeps a strip when closed (`columns.ts`). */
export type PaneKind = "sessions";
export type PaneDef = {
  label: string; list: PaneKind; stub?: boolean;
  /** Addresses under the view that draw no pane, as regular-expression sources matched against the pathname: a page the prototype
   *  draws full width (a turn's trace, Watch) is still the view's, and has no list beside it. */
  hideOn?: readonly string[];
};

/** One tab inside a surface. `path` is ABSOLUTE with no query string: `ui/SubNav.tsx`'s `isOn` compares `pathname`. */
export type TabDef = {
  id: string;
  title: string;
  path: string;
  /** Shown as the tab's own heading when it is the active one. */
  eyebrow?: string;
  /** One line under the heading — what you came to this tab to find out. */
  blurb?: string;
  icon?: IconName;
  badge?: BadgeKey;
  /** True for the tab the surface shows when no sibling matches the URL. */
  index?: boolean;
  hidden?: boolean;
  /** The manual page this tab's `?` opens, when the room's own page is not the answer; usually omitted. */
  doc?: string;
};

/** A surface, as data: everything here survives `JSON.stringify`. */
export type ViewMeta = {
  /** STABLE: `parent`, `go:<id>`, `view:<id>` and tests key on it. Not the title or the path (`data` is the Memory door). */
  id: string;
  /** What the door and the page heading say. */
  title: string;
  path: string;
  order: number;
  /** The rail slot this surface IS, when it is one. Present on exactly one view per slot. */
  slot?: SlotId;
  /** The slot the rail lights while this view is open, when that is not the view's own: Approvals is a page of Today, so it lights Today and
   *  carries a way back to it (`parent`), and no door of the rail is its own. */
  lights?: SlotId;
  /** A top-level address; `RAIL_SECTIONS` says which doors the rail draws. A door names no
   *  `parent`; the type does not forbid both, and `slotOf` (`shell/nav.ts`) would return the
   *  slot and never read the parent. */
  door?: boolean;
  /** A page that is neither a door nor inside one, so it has no back link. A named flag, never a missing `parent`: absence is how a
   *  page silently loses its way up. */
  home?: boolean;
  /** Drawn alone: no rail, no top bar, no tabs. For a screen that is a flow of its own (first-run setup), which has one way forward and one way out. */
  bare?: boolean;
  /** The view this one belongs under, for `BackLink`. Required on every row without a `slot` or `home`. */
  parent?: string;
  icon?: IconName;
  badge?: BadgeKey;
  /** One line — the rail's tooltip, the palette's subtitle, the docs index. */
  blurb: string;
  /** The manual page the `?` affordance opens; `false` draws no affordance. */
  doc?: string | false;
  pane?: PaneDef;
  /** Each address under this door is a row of the rail's own (`/spaces/<name>`) or a tab of one (`/spaces/<name>/plugins`), not a level below it: the rail names
   *  where you are, and the door's index is the rail's heading. `levels` are the exceptions. */
  listed?: boolean;
  /** Under a `listed` door, the sub-paths that are a level below it and not a row of the rail (`/new`): they draw the way up to the door. */
  levels?: readonly string[];
  tabs?: readonly TabDef[];
  /** Sub-paths of this view whose way up is not the view itself: a page of the flow that led there (Add is reached from Discover, an install from Add).
   *  The longest `at` that is the address or a prefix of it wins; `BackLink` draws `label` and goes to `to`. */
  ups?: readonly { at: string; to: string; label: string }[];
  /** The literal sub-path whose content this view's own index route ALSO renders. */
  indexAlias?: string;
  /** The component owns its own `<Routes>`, mounted as `path/*`; a flat view is mounted exactly, so an unknown sub-path is `NotFound`. */
  nested?: boolean;
};
