/* One block of a space (`docs/specs/spaces.md`): a card of the closed kit (`list`, `table`, `stats`, `status`) drawn from the last result of the watch rule it reads, or from the rows
 * of a feed the console composes (its chats, memory, tasks). The block draws what its source is in now: data (`ready`, and `stale` with when it was read and why the latest
 * read failed), or a sentence for why not (`waiting`, `failed`, `off`). An empty block says plainly what would fill it and offers the action (`fix` for a read that is off,
 * `empty` for a feed with no rows). Colour never comes from content: a value is neutral, `--stop` is only a read that failed, and a meter does not change colour. The result
 * and every sentence a rule says are a stranger's words, so they are drawn through `Shown`; only a feed's rows (the console's own, `linked`) can carry a link. A block that
 * waits on something that does not exist yet is not drawn at all (`kernel/lib/spaces.built`). */
import { Suspense, lazy, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { SpaceBlockDef, SpaceRule } from "../../contract/wire";
import { when } from "../lib/format";
import { visible } from "../lib/visible";
import { Markdown } from "./Markdown";
import { Meter } from "./Meter";
import { Shown } from "./Shown";
import { Tag } from "./Tag";
import { LABELLED, MAX_ROWS, cellText, has, isWords, label, localTimes, markdownish, nothingIn, percent, readAgo, reading, seriesOf, timeOf, unitOf, type Row } from "./spaceData";

const Spark = lazy(() => import("./Spark"));

const TAG = { stale: ["stop", "Stale"], failed: ["stop", "Failed"], waiting: ["neutral", "Not read yet"], off: ["neutral", "Off"] } as const;

/** "backup-status" is "Backup status": a block has an id and a title of its own only when its template gave one. */
export const titleOf = (id: string): string => (id.charAt(0).toUpperCase() + id.slice(1)).replace(/-/g, " ");

/** The name a block is called: its own title, else its id said as words. */
export const blockTitle = (block: SpaceBlockDef): string => block.title ?? titleOf(block.id);

/** What a block is drawn from now: a rule's last result (a `SpaceRule`), or a feed's rows, which have no plugin, tool or clock. Both carry a state, the sentence for why not,
 *  when the data was read and the data. */
export type BlockRead = Pick<SpaceRule, "state" | "says" | "at" | "data"> & Partial<Pick<SpaceRule, "plugin" | "tool" | "every">>;

/** What to say, and offer, when a block has nothing to draw: `says` in the page's own words, `action` the control that would fill it. */
export type Fill = { says: string; action?: ReactNode; tag?: string };

const Note = ({ children }: { children: ReactNode }) => <p className="m-0 break-words px-4 pb-3 text-body text-fg-dim">{children}</p>;

/** A column a row lacks is a dash: a blank would read as an empty answer, and it is not one. */
const DASH = "—";

function Value({ column, row, big }: { column: string; row: Row; big?: boolean }) {
  if (!has(row, column)) return <span className="text-fg-dimmer" title="Not in this answer">{DASH}</span>;
  const value = row[column];
  const said = timeOf(column, value) ?? unitOf(column, value);
  if (said !== null) return <>{said}</>;
  const pct = percent(column, value);
  return pct === null ? <Shown text={cellText(value)} /> : <Meter value={pct} label={column} big={big} />;
}

/** The quiet line under a row: each column it names that the row has and that says something, a sentence someone said under its header word ("Last said: ..."), since a list draws no header, and none when nothing was said. */
const text = (row: Row, columns: string[]): string =>
  columns.filter((c) => has(row, c))
    .map((c) => ({ c, said: LABELLED.has(c) && row[c] === "" ? "" : timeOf(c, row[c]) ?? unitOf(c, row[c]) ?? cellText(row[c]) }))
    .filter(({ said }) => said)
    .map(({ c, said }) => (LABELLED.has(c) ? `${label(c)}: ${said}` : said)).join(" · ");

/** Where a row of the console's own opens, if it names one: an app path, and only that. */
const pathOf = (row: Row): string | null => (typeof row.to === "string" && /^\/[A-Za-z0-9/_-]*$/.test(row.to) ? row.to : null);

function Table({ columns, rows }: { columns: string[]; rows: Row[] }) {
  return (
    <div className="scroll-x pb-1">
      <table className="tbl">
        <thead><tr>{columns.map((c) => <th key={c}>{label(c)}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => <tr key={i}>{columns.map((c) => <td key={c}><Value column={c} row={row} /></td>)}</tr>)}
        </tbody>
      </table>
    </div>
  );
}

/** A `list` is a line each (its first column, then the rest quietly under it); a `status` is the same with the second column as a tag. */
function Lines({ block, rows, linked }: { block: SpaceBlockDef; rows: Row[]; linked: boolean }) {
  const [first = "", ...others] = block.columns;
  const status = block.kind === "status";
  const state = status ? others[0] : undefined;
  const details = status ? others.slice(1) : others;
  return (
    <ul className="m-0 list-none p-0 pb-1">
      {rows.map((row, i) => {
        const note = text(row, details);
        const to = linked ? pathOf(row) : null;
        const head = <Value column={first} row={row} />;
        return (
          <li key={i} className={`border-t border-line px-4 py-2 first:border-t-0 ${to ? "relative max-nav:min-h-11 hover:bg-surface-2" : ""}`}>
            <div className="flex items-center gap-2">
              <span className="min-w-0 break-words text-body text-fg">
                {to ? <Link to={to} className="text-fg no-underline after:absolute after:inset-0">{head}</Link> : head}
              </span>
              {state ? <span className="ml-auto"><Tag>{has(row, state) ? <Shown text={cellText(row[state])} /> : DASH}</Tag></span> : null}
            </div>
            {note ? <div className="break-words text-meta text-fg-dim"><Shown text={note} /></div> : null}
          </li>
        );
      })}
    </ul>
  );
}

function Stats({ columns, row }: { columns: string[]; row: Row }) {
  const lines = columns.flatMap((c) => { const series = seriesOf(row[c]); return series ? [{ c, series }] : []; });
  return (
    <div className="flex flex-col gap-3 px-4 pb-3">
      <dl className="m-0 grid grid-cols-[repeat(auto-fit,minmax(7rem,1fr))] gap-x-4 gap-y-3">
        {columns.map((c) => {
          const series = lines.find((line) => line.c === c)?.series;
          return (
            <div key={c} className="min-w-0">
              <dt className="text-meta text-fg-dimmer">{label(c)}</dt>
              <dd className="m-0 mt-0.5 break-words font-mono text-num tnum text-fg">
                {series ? <Shown text={cellText(series[series.length - 1])} /> : <Value column={c} row={row} big />}
              </dd>
            </div>
          );
        })}
      </dl>
      {lines.map(({ c, series }) => (
        <Suspense key={c} fallback={<div className="skeleton h-14" aria-hidden="true" />}>
          <Spark points={series} label={`${c}, the last ${series.length} readings`} />
        </Suspense>
      ))}
    </div>
  );
}

/** A sentence in the page's own words with the control that would fill the block, under it. */
const Filling = ({ fill }: { fill: Fill }) => (
  <div className="flex flex-col items-start gap-2 px-4 pb-3">
    <p className="m-0 break-words text-body text-fg-dim">{fill.says}</p>
    {fill.action}
  </div>
);

/** A tool's answer in markdown, drawn as the chat draws one. It is a stranger's words: a character that acts is written out first (`visible`), a link is drawn as its label and is not a link (`bare`: a
 *  plugin's text must not be a way out of the console's own chrome), and a timestamp in it is said in the owner's time. Cut at `MAX_ROWS` lines with the rest counted. */
function Words({ text }: { text: string }) {
  const lines = localTimes(visible(text, true)).split("\n");
  let seen = 0;
  const cut = lines.findIndex((line) => line.trim() !== "" && ++seen > MAX_ROWS);
  const kept = cut < 0 ? lines : lines.slice(0, cut);
  const more = cut < 0 ? 0 : lines.slice(cut).filter((line) => line.trim() !== "").length;
  return (
    <div className="min-w-0 break-words px-4 pb-3 text-body text-fg [&_:is(h1,h2,h3)]:mb-1 [&_:is(h1,h2,h3)]:mt-0 [&_:is(h1,h2,h3)]:font-sans [&_:is(h1,h2,h3)]:text-ui [&_:is(h1,h2,h3)]:font-semibold [&_:is(ul,ol)]:my-1 [&_p]:my-1">
      <Markdown source={kept.join("\n")} bare />
      {more ? <p className="m-0 mt-1 text-meta text-fg-dimmer">{`and ${more} more`}</p> : null}
    </div>
  );
}

function Body({ block, rule, empty, linked }: { block: SpaceBlockDef; rule: BlockRead; empty?: Fill; linked: boolean }) {
  if (!rule.data) return <Note>{rule.says ? <Shown text={rule.says} /> : "Nothing has been read yet."}</Note>;
  if (empty && nothingIn(rule.data)) return <Filling fill={empty} />;
  if (isWords(rule.data) && block.columns.includes("text") && markdownish(String(rule.data.text))) return <Words text={String(rule.data.text)} />;
  const { rows, none, left } = reading(block, rule.data);
  if (none) return <Note><Shown text={none} /></Note>;
  const shown = rows.slice(0, MAX_ROWS);
  return (
    <>
      {block.kind === "table" ? <Table columns={block.columns} rows={shown} />
        : block.kind === "stats" ? <Stats columns={block.columns} row={rows[0] ?? {}} />
        : <Lines block={block} rows={shown} linked={linked} />}
      {rows.length > shown.length ? <p className="m-0 px-4 pb-2 text-meta text-fg-dimmer">{`and ${rows.length - shown.length} more`}</p> : null}
      {/* What the drawing leaves out of the answer stays one tap away and is not the first thing a tile says. */}
      {left ? (
        <details className="px-4 pb-2 text-meta text-fg-dimmer">
          <summary className="cursor-pointer">More in the answer</summary>
          <p className="m-0 mt-1 break-words text-fg-dimmer"><Shown text={left} /></p>
        </details>
      ) : null}
    </>
  );
}

/** `by` is the byline where the page draws its own (the plugin as the prototype does); left out, a rule's plugin is named in text. `tip` says exactly which tool and clock when the byline is
 *  hovered; `foot` replaces "Read 4 min ago" under a feed's rows. `fix` replaces the sentence of a read that is off with what would turn it on, `broke` the sentence of a read that failed with the cause in the page's words (a rule's own sentence is the room's record, not the owner's), and `empty` is what a feed with no
 *  rows says. */
export function SpaceBlock({ block, rule, by, foot, fix, broke, empty, linked = false }: {
  block: SpaceBlockDef; rule: BlockRead; by?: ReactNode; foot?: string; fix?: Fill; broke?: Fill; empty?: Fill; linked?: boolean;
}) {
  const tag = rule.state === "ready" ? null : TAG[rule.state];
  const title = blockTitle(block);
  const byline = by ?? (rule.plugin ? `from ${rule.plugin}` : null);
  return (
    <section aria-label={title} data-state={rule.state} className="card flex min-w-0 flex-1 flex-col overflow-hidden">
      <header className="flex items-center gap-2 px-4 pb-2 pt-3">
        <h3 className="m-0 text-ui font-semibold text-fg">{title}</h3>
        {tag ? <Tag tone={tag[0]}>{rule.state === "off" && fix?.tag ? fix.tag : tag[1]}</Tag> : null}
        {byline ? <span className="ml-auto flex min-w-0 items-center gap-1.5 truncate text-meta text-fg-dimmer" title={rule.tool ? `${rule.tool}, every ${rule.every}` : undefined}>{byline}</span> : null}
      </header>
      {rule.state === "stale" ? (
        <p className="m-0 px-4 pb-2 text-meta text-fg-dim">
          {`Last read ${when(rule.at)}, ${readAgo(rule.at ?? 0)}. The latest read failed: `}{broke ? broke.says : <Shown text={rule.says} />}
        </p>
      ) : null}
      {rule.state === "off" && fix ? <Filling fill={fix} />
        : rule.state === "failed" && broke ? <Filling fill={broke} />
        : rule.state === "off" || rule.state === "waiting" || rule.state === "failed" ? <Note><Shown text={rule.says} /></Note>
        : <Body block={block} rule={rule} empty={empty} linked={linked} />}
      {foot ? <p className="m-0 mt-auto px-4 pb-3 text-meta text-fg-dimmer">{foot}</p>
        : rule.state === "ready" && rule.at && rule.tool ? <p className="m-0 mt-auto px-4 pb-3 text-meta text-fg-dimmer">{`Read ${readAgo(rule.at)}`}</p> : null}
    </section>
  );
}
