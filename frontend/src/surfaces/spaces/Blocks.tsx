/* The blocks of a space's dashboard, in the order the space keeps them, minus the ones the owner turned off. Each is drawn from its own source: a watch rule's last result
 * (a plugin's, so a stranger's), the rows of a feed the console composes, a widget of the file index, a link out to an app that cannot be framed (`LinkedApp`), or, when what
 * would fill it does not exist yet, a statement of what it waits on. A block that has nothing says what would fill it and offers the action (`fills.tsx`). A table takes the row; the rest share it, and a widget of the index sits where the
 * prototype puts it. One column under the phone line. */
import type { ReactNode } from "react";

import type { SpaceBlockDef, SpaceBlocks, SpaceFiles, SpaceRow } from "../../contract/wire";
import type { Resource } from "../../kernel/lib/useResource";
import { Byline } from "../../kernel/ui/Byline";
import { SpaceBlock, blockTitle, type BlockRead } from "../../kernel/ui/SpaceBlock";
import { FILE_SPAN, FileBlock } from "./Documents";
import { LinkedApp } from "./LinkedApp";
import { NeedsSetup } from "./NeedsSetup";
import { unfed, type Need } from "./needs";
import { feedFill, ruleBroke, ruleFix, type Retry } from "./fills";
import type { Plugins } from "./known";
import type { Read } from "./Sources";
import { FILL } from "./words";

const SPAN = { table: "nav:col-span-6", list: "nav:col-span-3", stats: "nav:col-span-3", status: "nav:col-span-3" } as const;

type Props = {
  row: SpaceRow; title: string; view: SpaceBlocks; hide: string[]; plugins: Plugins;
  files: Resource<SpaceFiles | null>; sources: Resource<Read>; chat: { start: () => void; busy: boolean };
  /** The plugins this dashboard cannot draw yet, one "Needs setup" widget each (`needs.ts`), in place of every widget that reads them. */
  needs: Need[];
  /** A failed tile's Try again. */
  retry: Retry;
};

function Cell({ block, view, row, title, plugins, files, sources, chat, retry }: Props & { block: SpaceBlockDef }): ReactNode {
  const name = blockTitle(block);
  if (block.app) return <LinkedApp app={block.app} title={name} />;
  if (block.feed && block.feed.startsWith("files-")) return <FileBlock feed={block.feed} title={name} by={files.data ? plugins.of(files.data.plugin).title : ""} row={row} files={files} sources={sources} />;
  if (block.feed) {
    const fed = view.feeds?.[block.id];
    const read: BlockRead = fed ? { state: fed.state, says: fed.says, at: fed.at, data: fed.data } : { state: "failed", says: FILL.lost, at: null, data: null };
    return <SpaceBlock block={block} rule={read} by="this space" foot={fed?.note || undefined} empty={feedFill(block.feed, row, title, chat)} linked />;
  }
  const rule = view.watch.find((w) => w.id === block.from);
  return rule ? <SpaceBlock block={block} rule={rule} by={<Byline name={plugins.of(rule.plugin).title} />} fix={ruleFix(rule, plugins, view.missing ?? [])} broke={ruleBroke(rule, plugins, retry)} /> : null;
}

/** The grid column a block takes. */
const spanOf = (block: SpaceBlockDef): string => (block.app && "nav:col-span-6") || (block.feed && FILE_SPAN[block.feed]) || SPAN[block.kind ?? "list"];

export function Blocks(props: Props) {
  /* The widgets of the file index share one read. If it cannot be read the first of them says so, once, with the way to try again, and the rest wait for it. */
  const unread = !!props.files.error && !props.files.data;
  let said = false;
  const fed = unfed(props.view, props.plugins);
  const shown = props.view.blocks.filter((block) => {
    if (props.hide.includes(block.id) || fed.has(block.id)) return false;
    if (!unread || !block.feed?.startsWith("files-")) return true;
    return !said && (said = true);
  });
  return (
    <div className="grid grid-cols-1 gap-gap nav:grid-cols-6">
      {shown.map((block) => <div key={block.id} className={`flex min-w-0 flex-col ${spanOf(block)}`}><Cell {...props} block={block} /></div>)}
      {props.needs.map((need) => <div key={`needs:${need.name}`} className="flex min-w-0 flex-col nav:col-span-3"><NeedsSetup need={need} plugins={props.plugins} /></div>)}
    </div>
  );
}
