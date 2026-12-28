/* Parked overnight: the calls a task's run kept for the owner's tap, above the owner's tasks, as the prototype draws it: the same morning card Today
 * draws (one component, `kernel/ui/MorningCard`), grouped by task, with the one note that says why a task never writes on its own. Cards come from the
 * sentinel's own list (`GET /parked`); a read that failed says so with its Retry; a quiet night draws no section. A thousand cards cannot be: the
 * sentinel holds thirty open at most, and past `MORNING_MAX.tasks` the section says how many it is not drawing.
 *
 * ONLY WHAT WAITS LEADS. The cards already decided today are history: they sit under the owner's tasks behind one closed row (`DecidedFold`), so three days of
 * walks never push "Your tasks", the page's subject, down the screen. */
import { useState } from "react";

import { Icon } from "../../kernel/ui/Icon";
import { byTask, decidedToday, MORNING, MORNING_MAX, nightOf } from "../../kernel/lib/morning";
import { usePluginNames } from "../../kernel/lib/pluginNames";
import { useParked } from "../../kernel/lib/useParked";
import { DecidedCard, MorningCard } from "../../kernel/ui/MorningCard";
import { RefusedNote } from "../../kernel/ui/RefusedNote";
import { Failed } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";

/** What the night parked, read once for the page: the sentinel's list, the queue, and the plugins' names the cards use. Tasks passes it to both halves. */
export function useNight() {
  const { parked, approvals } = useParked();
  const plugins = usePluginNames();
  const night = nightOf(parked.error ? null : parked.data);
  return { parked, approvals, plugins, night };
}
export type Night = ReturnType<typeof useNight>;

/** The waiting cards, the failed read and what the night refused, above the owner's tasks. Nothing on a night that left nothing for the owner. */
export function Parked({ now, state }: { now: number; state: Night }) {
  const { parked, approvals, night, plugins: named } = state;
  const cards = night?.readable ? night.cards : [];
  const shown = cards.slice(0, MORNING_MAX.tasks);
  const unreadable = night !== null && !night.readable;
  if (!parked.error && !unreadable && !cards.length && !night?.refused?.count) return null;
  const rowOf = (id: number | null) => (id === null ? null : approvals.data?.find((row) => row.id === id) ?? null);
  return (
    <section aria-label={MORNING.title} data-testid="parked-overnight" className="mb-7">
      <h2 className="m-0 mb-3 flex items-center gap-2 text-title font-semibold text-fg">
        {MORNING.title}
        {cards.length ? <Tag tone="signal">{cards.length}</Tag> : null}
      </h2>
      {parked.error ? <Failed error={parked.error} retry={parked.reload} read={MORNING.read} /> : null}
      {unreadable ? <Failed error={night!.says} retry={parked.reload} read={MORNING.read} /> : null}
      {byTask(shown).map((group) => (
        <div key={group.task} data-testid="morning-group" className="mb-4">
          <p className="m-0 mb-2 text-body font-semibold text-fg-dim [overflow-wrap:anywhere]">{MORNING.group(group.task, group.cards.length)}</p>
          <div className="grid grid-cols-2 gap-4 max-nav:grid-cols-1">
            {group.cards.map((card) => <MorningCard key={card.id} card={card} row={rowOf(card.approval_id)} plugins={named} now={now} onTapped={parked.reload} />)}
          </div>
        </div>
      ))}
      {cards.length > shown.length ? <p className="m-0 mb-3 text-body text-fg-dim">{MORNING.capped(shown.length, cards.length)}</p> : null}
      <RefusedNote refused={night?.refused ?? null} now={now} />
      <p className="m-0 mt-2 text-meta text-fg-dimmer">{MORNING.note}</p>
    </section>
  );
}

/** The cards decided today, closed by default under the owner's tasks: one row that says how many, and the cards when it is opened. */
export function DecidedFold({ now, state }: { now: number; state: Night }) {
  const [open, setOpen] = useState(false);
  const { night, plugins: named } = state;
  const decided = night?.readable ? decidedToday(night.recent, now).slice(0, MORNING_MAX.tasks) : [];
  if (!decided.length) return null;
  return (
    <section aria-label={MORNING.decidedTitle} data-testid="decided-overnight" className="mt-7">
      <h2 className="m-0 mb-3 text-title font-semibold text-fg">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
          className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-inherit sm:min-h-0">
          <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />{MORNING.decidedTitle} · {decided.length}
        </button>
      </h2>
      {open ? (
        <div className="grid grid-cols-2 gap-4 max-nav:grid-cols-1">
          {decided.map((item) => <DecidedCard key={`${item.approval_id}:${item.run_trace}`} item={item} plugins={named} now={now} />)}
        </div>
      ) : null}
    </section>
  );
}
