/* The page's tabs, as the prototype draws them: links (the reading is in the URL), the lit one underlined in the brand colour, and a count on a tab that has one
 * (Chats, Sources, Plugins). A count is drawn only once it is known: a tab never says 0 for a number not read yet. On a phone each is a 44px target and the bar scrolls. */
import { Link } from "react-router-dom";

import { ScrollNav } from "../../kernel/ui/ScrollNav";
import { ADDRESS, TABS, type Tab } from "./words";

export type Counts = Partial<Record<Tab, number | undefined>>;

const ORDER: Tab[] = ["dashboard", "chats", "sources", "plugins", "memory"];

export function Tabs({ name, tab, counts }: { name: string; tab: Tab; counts: Counts }) {
  return (
    <ScrollNav label={TABS.label}>
      {ORDER.map((id) => {
        const n = counts[id];
        return (
          <Link key={id} to={id === "dashboard" ? ADDRESS(name) : `${ADDRESS(name)}/${id}`} aria-current={id === tab ? "page" : undefined}
            className={`-mb-px inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3 pb-[0.6875rem] pt-[0.5625rem] text-ui font-semibold no-underline max-nav:min-h-11
                        ${id === tab ? "border-brand text-fg" : "border-transparent text-fg-dimmer hover:text-fg"}`}>
            {TABS[id]}
            {n ? <span className="grid h-[1.125rem] min-w-[1.125rem] place-items-center rounded-pill bg-surface-3 px-[0.3125rem] text-eyebrow font-bold text-fg-dim">{n}</span> : null}
          </Link>
        );
      })}
    </ScrollNav>
  );
}
