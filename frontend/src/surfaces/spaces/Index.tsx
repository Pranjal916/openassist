/* The Spaces page, as the prototype draws it: what a space is made of, the spaces the owner has (a card each: its tile, name, what it is made from, the plugins it
 * names, and what is in it), and the templates a new one starts from. A template only pre-picks: nothing installs until each card is accepted. */
import { Link } from "react-router-dom";

import type { SpaceFiles, SpaceRow, SpaceSummary } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { readSummaries, spaceIcon, summaryLine, useSpaces } from "../../kernel/lib/spaces";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Page } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { SpaceTile } from "../../kernel/ui/SpaceTile";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { useKnownPlugins, type Plugins } from "./known";
import { PackFold, splitPack, TemplateLink, templateName, useTemplates } from "../../kernel/ui/SpaceTemplates";
import { needsOf } from "./needs";
import { OpenedNote } from "./OpenedNote";
import { ADDRESS, INDEX, PATH } from "./words";

const H2 = "m-0 mb-3 flex items-center gap-2 text-lead font-semibold text-fg";

/** The plugin a source names: a checked or registry source is the part after the colon, and a registry name's last segment. The card says it by the name the checked list gives it. */
const pluginOf = (source: string): string => (source.split(":")[1] ?? source).split("/").pop() ?? source;

const count = (n: number, one: string, many: string) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** The line under a card's name, read from the space as it is now: what its widgets last said (`summaryLine`, from the numbers the server counted once for every page that says them), and for a
 *  space that indexes files, what the index holds. The template it came from stands in until the read answers and when it cannot be read: a line that is not known is not made up. */
function useSub(row: SpaceRow, summary: SpaceSummary | null, from: string | null, plugins: Plugins): string {
  /* A space that reads folders says what its index holds: "3 folders · 4,530 files". The read is only made for such a space. */
  const files = useResource<SpaceFiles | null>(() => (row.files ? api<SpaceFiles>(`${PATH.spaces}/${encodeURIComponent(row.name)}/files`) : Promise.resolve(null)), [row.name, row.files]);
  /* The same count as the space's own page (`needs.ts`): a widget of a plugin that is not installed is that plugin's one "Needs setup". */
  const needs = needsOf(row, summary?.unfed ?? [], plugins);
  const held = files.data && !files.error ? `${count(files.data.folders.length, "folder", "folders")} · ${count(files.data.files, "file", "files")}` : null;
  const known = summary && summary.widgets + needs.length > 0 ? summaryLine(summary, needs.length) : null;
  return [held, known].filter(Boolean).join(" · ") || (from ? `From the ${from} template` : "A space of the checked list");
}

function Card({ row, summary, from, plugins }: { row: SpaceRow; summary: SpaceSummary | null; from: string | null; plugins: Plugins }) {
  const sub = useSub(row, summary, from, plugins);
  return (
    <Link to={ADDRESS(row.name)} className="flex flex-col gap-3 rounded-l bg-surface p-[1.125rem] text-fg no-underline [box-shadow:var(--shadow-1)] hover:[box-shadow:var(--shadow-2)]">
      <div className="flex items-center gap-3">
        <SpaceTile icon={spaceIcon(row.icon)} hue={row.hue} />
        <div className="min-w-0">
          <div className="truncate text-lead font-semibold">{row.title}</div>
          <div className="truncate text-meta text-fg-dimmer">{sub}</div>
        </div>
      </div>
      {plugins.installedSources(row.plugins).length ? (
        <div className="flex flex-wrap gap-2 text-meta text-fg-dimmer">
          {row.plugins.filter((source) => plugins.installedSources([source]).length > 0).map((source) => {
            const title = plugins.of(pluginOf(source)).title;
            return <span key={source} className="inline-flex items-center gap-1.5"><span className="[&>span]:size-4.5 [&>span]:rounded-sm [&>span]:text-[0.5rem]"><PluginAvatar name={title} /></span>{title}</span>;
          })}
        </div>
      ) : null}
      <div className="text-meta text-fg-dimmer">{count(row.chats, "chat", "chats")}</div>
    </Link>
  );
}

export default function Index() {
  const { rows, error } = useSpaces();
  const templates = useTemplates();
  const plugins = useKnownPlugins();
  /* ONE READ FOR EVERY CARD, counted on the server like Today's rows: a space it could not read has no entry and its card says what it knows without it. */
  const summaries = useResource<Map<string, SpaceSummary>>(readSummaries, [rows]);
  return (
    <Page title={INDEX.title} subtitle={INDEX.subtitle}
      actions={<Button primary to={`${PATH.spaces}/new`}><span className="inline-flex items-center gap-1.5"><Icon name="plus" size={14} />{INDEX.add}</span></Button>}>
      {rows ? <OpenedNote rows={rows} /> : null}
      <section aria-label={INDEX.yours} className="mt-8">
        <h2 className={H2}>{INDEX.yours}</h2>
        {error ? <Failed error={error} read="your spaces" />
          : rows === null ? <Skeleton lines={3} shape="card" />
          : rows.length === 0 ? <div className="card p-8 text-center text-fg-dimmer">{INDEX.empty}</div>
          : <div className="grid grid-cols-1 gap-gap nav:grid-cols-3">{rows.map((row) => <Card key={row.name} row={row} summary={summaries.data?.get(row.name) ?? null} plugins={plugins} from={row.template ? templateName(templates.data, row.template) : null} />)}</div>}
      </section>
      <section aria-label={INDEX.templates} className="mt-8">
        <h2 className={H2}>{INDEX.templates}</h2>
        {templates.error ? <Failed error={templates.error} read="the templates" retry={templates.reload}  />
          : templates.data === null ? <Skeleton lines={3} shape="card" />
          : (() => {
            const [anyone, pack] = splitPack(templates.data);
            const grid = (list: typeof anyone) => <div className="grid grid-cols-1 gap-gap nav:grid-cols-3">{list.map((t) => <TemplateLink key={t.id} template={t} />)}</div>;
            return <>{grid(anyone)}<PackFold count={pack.length}>{grid(pack)}</PackFold></>;
          })()}
        <p className="m-0 mt-2.5 text-body italic text-fg-dimmer">{INDEX.note}</p>
      </section>
    </Page>
  );
}
