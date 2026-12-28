/* The analyst's finding as a card: who spoke and what it was about, when it ran and what became of its push, the finding's own sentence,
 * and the way to read it whole. The card is a pointer, never a verb: the analyst reads and files, and nothing here acts on a finding.
 * The sentence is a stranger's words, so it is drawn through `Shown`. */
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import type { AnalystFinding } from "./types";
import { FINDING, findingTitle, findingWhen, ICON, ICON_ROW, PATH } from "./words";

export function FindingCard({ finding, ranAt, others, now }: { finding: AnalystFinding; ranAt: number; others: number; now: number }) {
  const title = findingTitle(finding.rule);
  return (
    <article aria-label={title} className="card card-pad flex min-w-0 flex-col gap-2.5">
      <div className="flex items-center gap-2.5 text-body text-fg-dimmer">
        <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-m bg-stop-soft text-stop">
          <Icon name={ICON.finding} size={ICON_ROW} />
        </span>
        <div className="min-w-0 flex-1">
          <b className="block text-ui font-semibold text-fg">{title}</b>
          <span className="block tnum">{findingWhen(ranAt, finding.page, now)}</span>
        </div>
      </div>
      <p className="m-0 text-ui text-fg-dim [overflow-wrap:anywhere]"><Shown text={finding.what} /></p>
      <div className="flex flex-wrap items-center gap-2">
        <Button to={PATH.analyst}>{others > 0 ? FINDING.seeMany : FINDING.see}</Button>
        {others > 0 ? <span className="ml-auto text-meta text-fg-dimmer">{FINDING.more(others)}</span> : null}
      </div>
    </article>
  );
}
