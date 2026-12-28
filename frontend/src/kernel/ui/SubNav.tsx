/* The one way a screen offers its own sections: the prototype's tab bar, in the page's sans, one line that scrolls sideways under the phone line, 44px to tap
 * there, and the action colour under the tab you are on. One look for every page, so Activity, Plugins, Memory and a space read alike.
 *
 * Always a `<Link>`, never a `<button>`: the reading is in the URL, so switching it is a
 * navigation. The back button works, the link is copyable, and a refresh lands on the same
 * picture; a `<button>` looks identical and breaks all three. That is why this component
 * cannot be talked into rendering one: a filter over the current screen is a different
 * thing and uses `Chips`.
 */
import { Link, useLocation } from "react-router-dom";

import { Icon, type IconName } from "./Icon";
import { ScrollNav } from "./ScrollNav";

export type SubNavItem = {
  id: string;
  label: string;
  /** Absolute path, without a query string: `isOn` compares `pathname`, so a `to` carrying
   *  `?…` never lights. */
  to: string;
  /** When "current" is wider than the href: a detail page belongs to its parent's tab, and
   *  leaving the bar with nothing lit tells the reader they are nowhere. `shell/tabs.ts`
   *  synthesises this predicate for a door's tabs (the manifest's `index` flag marks the landing
   *  tab); a caller passes its own when the answer is not a fact about the pathname. */
  match?: (pathname: string) => boolean;
  icon?: IconName;
  badge?: number;
  /** `signal` wears the badge amber: something in the tab waits on the owner. */
  tone?: "signal";
  hint?: string;
};

export function SubNav({ items, label }: {
  items: SubNavItem[];
  /** Required: two unlabelled navs on one screen are indistinguishable to a screen reader. */
  label: string;
}) {
  const { pathname } = useLocation();
  const isOn = (item: SubNavItem) =>
    item.match ? item.match(pathname) : pathname === item.to || pathname.startsWith(item.to + "/");

  /* At most one item is lit, and it is the most specific match, not the first: the longest
   * `to` wins, because a deeper path is a narrower claim.
   *
   * And nothing matching lights nothing. A fallback to the first item would tell the reader
   * they were somewhere they were not, on any route in the room that is off the bar. An unlit
   * bar says "you are nowhere these tabs go", which is the truth. */
  const lit = items.filter(isOn);
  const active = lit.length
    ? lit.reduce((a, b) => (b.to.length > a.to.length ? b : a)).id
    : undefined;

  return (
    <ScrollNav label={label}>
      {items.map((item) => (
        <Link key={item.id} to={item.to} title={item.hint} aria-current={item.id === active ? "page" : undefined}
          className={`-mb-px inline-flex min-h-11 shrink-0 items-center gap-1.5 border-b-2 px-3 text-ui font-semibold whitespace-nowrap
                      no-underline nav:min-h-10 ${item.id === active ? "border-brand text-fg" : "border-transparent text-fg-dimmer hover:text-fg"}`}>
          {item.icon ? <Icon name={item.icon} /> : null}
          {item.label}
          {item.badge ? (
            <span className={`inline-grid h-[1.125rem] min-w-[1.125rem] place-items-center rounded-pill px-1.5 text-micro font-bold tnum
                              ${item.tone === "signal" ? "bg-signal-solid text-on-signal" : "bg-surface-3 text-fg-dim"}`}>
              {item.badge}
            </span>
          ) : null}
        </Link>
      ))}
    </ScrollNav>
  );
}
