/* One entry of the checked list as a card, on the Marketplace: its tile, name and tier, the list's one line about it, and at the foot where it is
 * from and either Installed (a fact on its line) or Add, which starts the install. `by` is the repository it is maintained at. */
import { Fragment, type ReactNode } from "react";

import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Tag } from "../../kernel/ui/Tag";
import { TierMark } from "../../kernel/ui/Tier";
import type { Checked } from "./types";

/** A repository path that may be wider than its card, broken where a person would break it (after a slash, underscore, dot or dash) and not in the middle of a word:
 *  `taylorwilsdon/google_workspac` over `e_mcp` read as two names. Each piece is drawn as text (`Shown`) and the break is a `<wbr>` between them. */
function breakable(path: string): ReactNode[] {
  const parts = path.split(/(?<=[/_.-])/);
  return parts.map((part, i) => <Fragment key={i}><Shown text={part} />{i < parts.length - 1 ? <wbr /> : null}</Fragment>);
}

export function CheckedCard({ entry, start, starting, by }: { entry: Checked; start: (source: string) => void; starting: string | null; by?: boolean }) {
  const source = `checked:${entry.name}`;
  return (
    <li className="flex flex-col gap-3 rounded-l border border-line bg-surface-2 p-4">
      <div className="flex items-center gap-3">
        <PluginAvatar name={entry.title} />
        <div className="min-w-0">
          <b className="block truncate text-body text-fg">{entry.title}</b>
          <TierMark tier={entry.tier} />
        </div>
      </div>
      {entry.blurb ? <p className="m-0 text-ui text-fg-dim"><Shown text={entry.blurb} /></p> : null}
      {by && entry.by ? <span data-testid="checked-by" className="font-mono text-micro text-fg-dimmer [overflow-wrap:break-word]">{breakable(entry.by)}</span> : null}
      <div className="mt-auto flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1 text-meta text-fg-dimmer"><Icon name="check" size={12} />Checked list</span>
        {entry.installed ? <Tag>Installed</Tag> : (
          <Button size="xs" label={`Add ${entry.name}`} busy={starting === source} onClick={() => start(source)}>Add</Button>
        )}
      </div>
    </li>
  );
}

/** The grid the cards sit in. */
export const CARDS = "m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-3 p-0";
