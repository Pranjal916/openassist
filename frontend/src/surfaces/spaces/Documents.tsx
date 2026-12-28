/* What a space that reads folders shows, as the prototype draws My Mac: an indexing banner and six widgets, each a block of the space (`files-ask`, `files-folders`, `files-types`,
 * `files-never`, `files-attention`, `files-recent`), so Customize orders, hides, removes and adds them like any other. Every figure is `GET /spaces/{name}/files`, read from the
 * index the scheduler fills a batch at a time, and read again every few seconds while it is filling. Ask is a search of the index (`/files/search`): it returns the files the words
 * are in and the text around them, drawn through `Shown` because it is a stranger's, and no model reads a file for it. A PDF, an image and an Office file are listed by name and
 * their text is Later. */
import { Suspense, lazy, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { FileSearch, SpaceFeedName, SpaceFiles, SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import { Byline } from "../../kernel/ui/Byline";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Fold, ProgressBar } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";
import { ThinkingMark } from "../../kernel/ui/Thinking";
import { AddControl, type Read } from "./Sources";
import { DOCS } from "./words";

const EditExclusions = lazy(() => import("./EditExclusions"));

/** While the index is filling it is read again this often; once it is full the page's own minute is enough. */
const FILLING_MS = 5000;

const when = (at: number) => new Date(at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

function Widget({ title, by, children }: { title: string; by?: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="card flex min-w-0 flex-1 flex-col overflow-hidden">
      <header className="flex items-center gap-2 px-4 pb-2 pt-3">
        <h3 className="m-0 text-ui font-semibold text-fg">{title}</h3>
        {by ? <span className="ml-auto flex min-w-0 items-center gap-1.5 truncate text-meta text-fg-dimmer"><Byline name={by} /></span> : null}
      </header>
      <div className="flex flex-1 flex-col gap-2 px-4 pb-3">{children}</div>
    </section>
  );
}

export function FilesBanner({ files }: { files: SpaceFiles }) {
  if (!files.indexing || files.folders.length === 0) return null;
  const listing = files.percent === null;
  return (
    <div role="status" className="card mb-4 flex items-start gap-3 p-4">
      <span className="mt-0.5 shrink-0"><ThinkingMark size={16} /></span>
      <div className="min-w-0 flex-1">
        <b className="text-ui font-semibold text-fg">{listing ? DOCS.banner.listing : DOCS.banner.reading(files.done, files.files, files.percent)}</b>
        <div className="text-body text-fg-dimmer">{DOCS.banner.sub}</div>
        {!listing ? <div className="mt-2"><ProgressBar fraction={(files.percent ?? 0) / 100} label="Indexed" /></div> : null}
      </div>
    </div>
  );
}

function Ask({ name, title, by }: { name: string; title: string; by: string }) {
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const [found, setFound] = useState<FileSearch | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const q = text.trim();
    if (!q || busy) return;
    setBusy(true); setSaid(null);
    api<FileSearch>(`/spaces/${encodeURIComponent(name)}/files/search?${new URLSearchParams({ q })}`)
      .then((got) => { setFound(got); setAsked(q); })
      .catch((e: unknown) => setSaid(errorText(e)))
      .finally(() => setBusy(false));
  };
  return (
    <Widget title={title} by={by}>
      <form onSubmit={submit} className="flex gap-2">
        <label className="sr-only" htmlFor="ask-docs">{DOCS.ask.label}</label>
        <input id="ask-docs" value={text} onChange={(e) => setText(e.target.value)} placeholder={DOCS.ask.placeholder} maxLength={300}
          className="h-11 min-w-0 flex-1 rounded-sm border border-line-ctl bg-surface px-3 text-ui text-fg placeholder:text-fg-dimmer focus:border-brand" />
        <Button primary type="submit" busy={busy} busyLabel={DOCS.ask.asking} disabled={!text.trim()}>
          <span className="inline-flex items-center gap-1.5"><Icon name="search" size={14} />{DOCS.ask.send}</span>
        </Button>
      </form>
      <Said text={said} bad />
      {found ? (
        <div aria-label={`Matches for ${asked}`} role="region" className="flex flex-col">
          {found.hits.length === 0 ? <p className="m-0 text-body text-fg-dim">{DOCS.ask.none}</p> : (
            <ul className="m-0 flex list-none flex-col p-0">
              {found.hits.map((hit) => (
                <li key={hit.path} className="border-t border-line py-2 first:border-t-0">
                  <div className="break-words font-mono text-ui font-medium text-fg"><Shown text={hit.path} /></div>
                  <div className="break-words text-body text-fg-dim">{hit.excerpt ? <Shown text={hit.excerpt} /> : <span className="italic text-fg-dimmer">{DOCS.ask.nameOnly}</span>}</div>
                </li>
              ))}
            </ul>
          )}
          {found.partial ? <p className="m-0 mt-1 text-meta text-fg-dimmer">{DOCS.ask.still}</p> : null}
        </div>
      ) : null}
      <p className="m-0 text-meta italic text-fg-dimmer">{DOCS.ask.note}</p>
    </Widget>
  );
}

const stateWords = (folder: SpaceFiles["folders"][number]) =>
  folder.state === "waiting" ? DOCS.folders.waiting : folder.state === "indexing" ? DOCS.folders.indexing(folder.percent)
    : folder.state === "indexed" ? DOCS.folders.indexed : folder.state === "failed" ? DOCS.folders.failed : DOCS.folders.blocked;

function Folders({ files, sources, title, by, space }: { files: SpaceFiles; sources: Resource<Read>; title: string; by: string; space: SpaceRow }) {
  return (
    <Widget title={title} by={by}>
      {files.folders.length === 0 ? <p className="m-0 text-body text-fg-dim">{DOCS.folders.none}</p> : files.folders.map((folder) => (
        <div key={folder.path} className="flex flex-col gap-1 border-t border-line pt-2 first:border-t-0 first:pt-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="break-all font-mono text-ui text-fg"><Shown text={folder.path} /></span>
            <Tag>{DOCS.folders.mode(folder.mode)}</Tag>
          </div>
          <div className="text-body text-fg-dimmer">{DOCS.folders.files(folder.files)} · {stateWords(folder)}</div>
          {folder.says ? <p className="m-0 text-meta text-fg-dim"><Shown text={folder.says} /></p> : null}
          {folder.percent !== null ? <ProgressBar fraction={folder.percent / 100} label={`${folder.path} indexed`} /> : null}
        </div>
      ))}
      {sources.data ? <div className="mt-1 flex flex-wrap items-center gap-2"><AddControl add={sources.data.add} reload={sources.reload} space={space} /></div> : null}
    </Widget>
  );
}

function Types({ files, title }: { files: SpaceFiles; title: string }) {
  const top = Math.max(1, ...files.types.map((t) => t.count));
  const listedOnly = files.types.some((t) => ["pdf", "image", "office"].includes(t.kind));
  return (
    <Widget title={title}>
      {files.types.length === 0 ? <p className="m-0 text-body text-fg-dim">—</p> : files.types.map((t) => (
        <div key={t.kind} className="grid grid-cols-[4.5rem_minmax(0,1fr)_auto] items-center gap-2 text-body">
          <span className="text-fg">{t.label}</span>
          <ProgressBar fraction={t.count / top} label={`${t.label} files`} />
          <span className="tnum text-right text-fg-dimmer">{t.count.toLocaleString()}</span>
        </div>
      ))}
      {listedOnly ? <p className="m-0 mt-1 text-meta text-fg-dimmer">{DOCS.types.laterNote}</p> : null}
    </Widget>
  );
}

function Never({ files, onEdit, title }: { files: SpaceFiles; onEdit: () => void; title: string }) {
  return (
    <Widget title={title}>
      <div className="flex flex-wrap gap-1.5">
        {files.never.shipped.map((p) => <Tag key={p}><span className="font-mono">{p}</span></Tag>)}
        {files.never.own.map((p) => <Tag key={`own-${p}`}><span className="font-mono" title={DOCS.never.mine}>{p}</span></Tag>)}
      </div>
      <p className="m-0 text-meta text-fg-dimmer">{DOCS.never.skipped}</p>
      <div><Button ghost size="xs" onClick={onEdit}>{DOCS.never.edit}</Button></div>
    </Widget>
  );
}

type Item = SpaceFiles["attention"][number];

/** Needs attention, one line per cause: a tool that is off keeps its own sentence and a link to its plugin; the folders and files one failure skipped are counted, their paths under a fold. */
function Attention({ files, title }: { files: SpaceFiles; title: string }) {
  const tools = files.attention.filter((i) => i.cause === "tool_off");
  const groups = (["not_listed", "too_large", "unreadable"] as const).map((cause) => [cause, files.attention.filter((i) => i.cause === cause)] as const).filter(([, items]) => items.length);
  return (
    <Widget title={title}>
      {files.attention.length === 0 ? <p className="m-0 text-body text-fg-dim">{DOCS.attention.none}</p> : (
        <ul className="m-0 flex list-none flex-col p-0">
          {tools.map((item) => (
            <li key={item.title} className="border-t border-line py-2 first:border-t-0 first:pt-0">
              <div className="flex items-center gap-2 text-ui font-medium text-fg">
                <span className="min-w-0 break-words"><Shown text={item.title} /></span>
                <Link to={`/plugins/${encodeURIComponent(files.plugin)}`} className="ml-auto shrink-0 text-meta text-brand no-underline hover:underline">Open {files.plugin}</Link>
              </div>
              <div className="text-body text-fg-dim"><Shown text={item.says} /></div>
            </li>
          ))}
          {groups.map(([cause, items]) => <Skipped key={cause} line={DOCS.attention[cause](items.length)} items={items} plain={cause === "too_large"} />)}
        </ul>
      )}
    </Widget>
  );
}

/** One cause's line with its paths under a fold; `plain` leaves out each path's sentence where the line already says it. */
const Skipped = ({ line, items, plain }: { line: string; items: readonly Item[]; plain: boolean }) => (
  <li className="border-t border-line py-2 first:border-t-0 first:pt-0">
    <Fold label={line} labelClassName="text-ui font-medium text-fg">
      <ul className="m-0 mt-1 flex list-none flex-col gap-1 p-0">
        {items.map((item) => (
          <li key={item.title} className="break-words text-body text-fg-dim">
            <span className="font-mono"><Shown text={item.title} /></span>{plain ? null : <> · <Shown text={item.says} /></>}
          </li>
        ))}
      </ul>
    </Fold>
  </li>
);

function Recent({ files, title, by }: { files: SpaceFiles; title: string; by: string }) {
  return (
    <Widget title={title} by={by}>
      {files.recent.length === 0 ? <p className="m-0 text-body text-fg-dim">{DOCS.recent.none}</p> : (
        <ul className="m-0 flex list-none flex-col p-0">
          {files.recent.map((r) => (
            <li key={`${r.path}:${r.at}`} className="flex items-start gap-3 border-t border-line py-2 first:border-t-0 first:pt-0">
              <span className="w-24 shrink-0 text-meta text-fg-dimmer">{when(r.at)}</span>
              <div className="min-w-0 flex-1 break-words font-mono text-ui text-fg"><Shown text={r.path} /></div>
              <Tag>{DOCS.recent[r.what]}</Tag>
            </li>
          ))}
        </ul>
      )}
    </Widget>
  );
}

/** The index of a space that reads folders, read once for the page: the head's line and the Documents section are the same read. None for a space that reads no folders. */
export function useFiles(row: SpaceRow): Resource<SpaceFiles | null> {
  return useResource<SpaceFiles | null>(() => (row.files ? api<SpaceFiles>(`/spaces/${encodeURIComponent(row.name)}/files`) : Promise.resolve(null)), [row.name, row.files]);
}

/** While the index fills it is read again every few seconds (and when the sources do), for as long as the page has a widget of it. */
export function useFilesLive(files: Resource<SpaceFiles | null>, sources: Resource<Read>, on: boolean): void {
  const { reload } = files;
  const filling = on && files.data?.indexing === true;
  useEffect(() => {
    if (!filling) return undefined;
    /* A timer, not the stream: the stream has no word for the index filling (a scheduler step writes a file of its own). One small read of the index every few seconds, only while it is
     * filling and the tab is shown; it stops when the index is full. */
    let timer = setTimeout(function tick() { if (document.visibilityState === "visible") reload(); timer = setTimeout(tick, FILLING_MS); }, FILLING_MS);
    return () => clearTimeout(timer);
  }, [filling, reload]);
  /* A folder added from the Folders widget is listed within a tick, so the page reads again when the sources do. */
  useEffect(() => { if (on) reload(); }, [on, sources.data, reload]);
}

/** Where each widget sits on the six-column grid, as the prototype lays My Mac out. */
export const FILE_SPAN: Record<string, string> = {
  "files-ask": "nav:col-span-6", "files-folders": "nav:col-span-4", "files-types": "nav:col-span-2",
  "files-never": "nav:col-span-3", "files-attention": "nav:col-span-3", "files-recent": "nav:col-span-3",
};

/** One widget of the index, as a block. Until the index is read it is a skeleton card, and if it cannot be read, a failure with a retry. */
export function FileBlock({ feed, title, by, row, files, sources }: { feed: SpaceFeedName; title: string; by: string; row: SpaceRow; files: Resource<SpaceFiles | null>; sources: Resource<Read> }) {
  const [editing, setEditing] = useState(false);
  const { reload } = files;
  if (files.error && !files.data) return <Failed error={files.error} read="this space's files" retry={reload} />;
  if (!files.data) return <Skeleton lines={1} shape="card" />;
  const data = files.data;
  return (
    <>
      {feed === "files-ask" ? <Ask name={row.name} title={title} by={by} />
        : feed === "files-folders" ? <Folders files={data} sources={sources} title={title} by={by} space={row} />
        : feed === "files-types" ? <Types files={data} title={title} />
        : feed === "files-never" ? <Never files={data} onEdit={() => setEditing(true)} title={title} />
        : feed === "files-attention" ? <Attention files={data} title={title} />
        : <Recent files={data} title={title} by={by} />}
      {editing ? (
        <Suspense fallback={null}>
          <EditExclusions name={row.name} files={data} onSaved={() => { setEditing(false); reload(); }} onClose={() => setEditing(false)} />
        </Suspense>
      ) : null}
    </>
  );
}
