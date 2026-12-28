/* Needs you: what waits on the owner, one row each, newest first. A card waiting is a row that opens Approvals
 * (an install card, its own page); a plugin that is installed and cannot start without a token is a row that
 * opens that plugin's page, where the token is added, and one that reads folders and was given none opens its page on the folder picker. The count in the title is both kinds, and the section draws only when its
 * reads have answered: one that failed says so in the place its rows would have been, with its Retry.
 *
 * The cards are decided in Approvals and in the thread, never from this list: a row is the way to a card, not
 * a verb, so a tap here signs nothing. */
import { Link } from "react-router-dom";

import { pluginName } from "../../kernel/lib/pluginName";
import { Icon } from "../../kernel/ui/Icon";
import { TAP } from "../../kernel/ui/kit";
import type { Resource } from "../../kernel/lib/useResource";
import type { HeldPlan } from "../../contract/wire";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";
import { Row, Tile } from "./Row";
import type { Approval, Plugin } from "./types";
import {
  cardDetail, cardPath, cardTitle, folderTitle, ICON, ICON_NOTE, INLINE_CARDS, letter, NEEDS, needsFolder, needsToken, PATH, READS,
  SKELETON, TAG_TONE, tokenTitle,
} from "./words";

const newest = (rows: Approval[]): Approval[] => [...rows].sort((a, b) => (b.requested_at ?? 0) - (a.requested_at ?? 0));

/** A card's tile: the first letter of the plugin's name, else the approvals glyph. */
function CardTile({ row, plugins }: { row: Approval; plugins: Plugin[] }) {
  return <Tile>{row.plugin ? letter(pluginName(row.plugin, plugins)) : <Icon name={ICON.approvals} size={ICON_NOTE} />}</Tile>;
}

/** Where a held plan is answered: its conversation, where the plan card is, or the run's own page when it has no conversation. */
const planPath = (plan: HeldPlan): string => (plan.session_id ? PATH.conversation(plan.session_id) : PATH.run(plan.trace_id));

function Rows({ cards, tokens, folders, stuck, plans, plugins, now }: { cards: Approval[]; tokens: Plugin[]; folders: Plugin[]; stuck: Approval[]; plans: HeldPlan[]; plugins: Plugin[]; now: number }) {
  const shown = newest(cards).slice(0, INLINE_CARDS);
  return (
    <ul aria-label={NEEDS.title} className="card m-0 list-none overflow-hidden p-0">
      {shown.map((row) => (
        <Row key={row.id} to={cardPath(row)} tile={<CardTile row={row} plugins={plugins} />} title={cardTitle(row, plugins)}
          detail={cardDetail(row, now, plugins)} tag={<Tag tone={TAG_TONE}>{NEEDS.waiting}</Tag>} />
      ))}
      {stuck.map((row) => (
        <Row key={`paused-${row.id}`} to={PATH.approvals} tile={<CardTile row={row} plugins={plugins} />} title={cardTitle(row, plugins)}
          detail={NEEDS.stuckDetail} tag={<Tag tone={TAG_TONE}>{NEEDS.paused}</Tag>} />
      ))}
      {plans.map((plan) => (
        <Row key={`plan-${plan.trace_id}`} to={planPath(plan)} tile={<Tile><Icon name={ICON.approvals} size={ICON_NOTE} /></Tile>} title={plan.title}
          detail={plan.card ? NEEDS.planDetail : NEEDS.planGone} tag={<Tag tone={TAG_TONE}>{NEEDS.plan}</Tag>} />
      ))}
      {tokens.map((plugin) => (
        <Row key={plugin.name} to={PATH.plugin(plugin.name)} tile={<Tile>{letter(plugin.title || plugin.name)}</Tile>}
          title={tokenTitle(plugin)} detail={NEEDS.tokenDetail} tag={<Tag tone={TAG_TONE}>{NEEDS.token}</Tag>} />
      ))}
      {folders.map((plugin) => (
        <Row key={`folder-${plugin.name}`} to={PATH.pickFolder(plugin.name)} tile={<Tile>{letter(plugin.title || plugin.name)}</Tile>}
          title={folderTitle(plugin)} detail={NEEDS.folderDetail} tag={<Tag tone={TAG_TONE}>{NEEDS.folder}</Tag>} />
      ))}
      {cards.length > INLINE_CARDS ? (
        <li className="border-t border-line">
          <Link to={PATH.approvals} className="flex min-h-11 items-center gap-1 px-4 text-body text-fg-dim no-underline hover:bg-surface-2">
            {NEEDS.more(cards.length - INLINE_CARDS)}<Icon name={ICON.next} size={ICON_NOTE} />
          </Link>
        </li>
      ) : null}
    </ul>
  );
}

/** `parked` is how many cards the night parked that wait on a tap: drawn above under Parked for you, counted here, so the title says the number the lede and the badge say. */
export function Needs({ approvals, plugins, now, parked = 0, stuck = [], plans = [] }: { approvals: Resource<Approval[]>; plugins: Resource<Plugin[]>; now: number; parked?: number; stuck?: Approval[]; plans?: HeldPlan[] }) {
  const cards = approvals.data ?? [];
  const tokens = needsToken(plugins.data ?? []);
  const folders = needsFolder(plugins.data ?? []);
  const own = cards.length + tokens.length + folders.length + stuck.length + plans.length;
  const count = own + parked;
  const answered = approvals.data !== null && plugins.data !== null;
  const reading = (approvals.first && approvals.loading) || (plugins.first && plugins.loading);
  return (
    <section aria-label={NEEDS.title} className="mt-6">
      <h2 className="m-0 mb-3 flex items-center gap-2 text-title font-semibold">
        {NEEDS.title}
        {count > 0 ? <Tag tone={TAG_TONE}>{count}</Tag> : null}
        <Link to={PATH.approvals} className={`ml-auto text-body font-medium text-brand no-underline hover:underline ${TAP}`}>{NEEDS.all}</Link>
      </h2>
      {approvals.error ? <Failed error={approvals.error} retry={approvals.reload} read={READS.approvals} /> : null}
      {plugins.error ? <Failed error={plugins.error} retry={plugins.reload} read={READS.plugins} /> : null}
      {reading && !approvals.error && !plugins.error ? <Skeleton lines={SKELETON.lines} shape={SKELETON.shape} /> : null}
      {own > 0 ? <Rows cards={cards} tokens={tokens} folders={folders} stuck={stuck} plans={plans} plugins={plugins.data ?? []} now={now} /> : null}
      {parked > 0 ? (
        <p data-testid="needs-parked" className={`m-0 text-body text-fg-dim ${own > 0 ? "mt-2 px-1" : "card flex min-h-14 items-center gap-2 px-4 text-ui"}`}>
          {own > 0 ? null : <Icon name={ICON.calm} size={ICON_NOTE} />}{own > 0 ? NEEDS.parkedAbove(parked) : NEEDS.onlyParkedAbove(parked)}
        </p>
      ) : null}
      {answered && count === 0 ? (
        <p className="card m-0 flex min-h-14 items-center gap-2 px-4 text-ui text-fg-dim">
          <Icon name={ICON.calm} size={ICON_NOTE} />{NEEDS.none}
        </p>
      ) : null}
    </section>
  );
}
