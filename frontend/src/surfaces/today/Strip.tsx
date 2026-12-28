/* THE STRIP of goals and ideas, as the prototype draws it under the ask box: cards that wrap onto the next line rather than running off the edge, each a goal the owner is working
 * toward or an idea the nightly job found, and each the way to somewhere: a goal opens the chat worked in last, an idea opens a place in the app.
 * An idea is only a link: it holds no tool, no argument and no grant, and a tap on it never does anything but go there. With nothing on it the strip
 * draws nothing, and a read that failed says so where it would have been.
 */
import { Link } from "react-router-dom";

import type { Resource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { Failed } from "../../kernel/ui/State";
import type { StripCard, StripRead } from "./types";
import { goalTitle, ICON, isGoal, READS, STRIP } from "./words";

function Card({ card, now }: { card: StripCard; now: number }) {
  const goal = isGoal(card);
  return (
    <Link to={card.href} role="listitem" data-testid="strip-card"
      className="flex min-w-0 flex-col gap-1.5 rounded-m bg-surface px-3.5 py-3 text-fg no-underline shadow-rest hover:shadow-[var(--shadow-2)]
                 pointer-coarse:min-h-11">
      <span className="flex items-center gap-1.5 text-eyebrow font-bold uppercase tracking-wide text-fg-dimmer">
        <Icon name={goal ? ICON.goal : ICON.idea} size={STRIP.glyph} />{goal ? STRIP.goal : STRIP.idea}
      </span>
      <span className="text-lead font-semibold leading-snug [overflow-wrap:anywhere]"><Shown text={goal ? goalTitle(card.title) : card.title} /></span>
      <span className="text-meta text-fg-dimmer [overflow-wrap:anywhere]">
        <Shown text={isGoal(card) ? STRIP.goalLine(card.chats, card.worked_ms, now) : card.why} />
      </span>
    </Link>
  );
}

export function Strip({ strip, now }: { strip: Resource<StripRead>; now: number }) {
  if (strip.error) return <section aria-label={STRIP.label} className="mt-6"><Failed error={strip.error} retry={strip.reload} read={READS.strip} /></section>;
  const items = strip.data?.items ?? [];
  if (!items.length) return null;
  return (
    <section aria-label={STRIP.label} className="mt-6">
      <div role="list" aria-label={STRIP.label} className="grid grid-cols-[repeat(auto-fill,minmax(14.25rem,1fr))] gap-2.5">
        {items.map((card) => <Card key={`${card.kind}:${card.id}`} card={card} now={now} />)}
      </div>
    </section>
  );
}
