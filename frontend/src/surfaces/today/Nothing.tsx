/* Today when nothing is connected: what works right now with no plugin, as chips that each start a real chat, and the two ways to connect
 * something. The chips are prompts the owner may send, not data; sending one is the deliberate act, as in the ask box. */
import { Link } from "react-router-dom";

import { Icon } from "../../kernel/ui/Icon";
import { EMPTY, ICON, ICON_NOTE } from "./words";

export function Nothing({ ask }: { ask: (words: string) => void }) {
  const links = [{ ...EMPTY.space, icon: ICON.spaces }, { ...EMPTY.plugins, icon: ICON.plugins }] as const;
  return (
    <section aria-label={EMPTY.title} className="card card-pad mt-6">
      <h2 className="m-0 flex items-center gap-2 text-title font-semibold text-fg"><Icon name={ICON.nothing} size={ICON_NOTE} />{EMPTY.title}</h2>
      <p className="m-0 mt-1 text-ui text-fg-dim">{EMPTY.intro}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        {EMPTY.chips.map((words) => <button key={words} type="button" className="chip min-h-11 sm:min-h-8" onClick={() => ask(words)}>{words}</button>)}
      </div>
      <ul className="m-0 mt-4 list-none overflow-hidden rounded-m border border-line p-0">
        {links.map((l) => (
          <li key={l.to}>
            <Link to={l.to} className="flex min-h-14 items-center gap-3 border-t border-line px-4 py-3 text-inherit no-underline first:border-t-0 hover:bg-surface-2 active:bg-surface-3">
              <Icon name={l.icon} size={ICON_NOTE} />
              <span className="min-w-0 flex-1"><span className="block text-ui font-medium text-fg">{l.title}</span><span className="block text-body text-fg-dim">{l.body}</span></span>
              <Icon name={ICON.next} size={ICON_NOTE} className="text-fg-dimmer" />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
