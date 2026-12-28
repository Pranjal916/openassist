/* One space, as the prototype draws it: its tile in the space's hue, its name and a line under it (what the blocks last said, and the template it came from),
 * Customize and New chat, the five tabs (Dashboard, Chats, Sources, Plugins, Memory), and on the dashboard the quick asks and the blocks the space keeps
 * (`GET /spaces/{name}/blocks`) minus the ones the owner turned off. A block is drawn from a plugin's rule, the console's own chats, memory or tasks, or the space's file index,
 * or says what it waits on (`Blocks.tsx`); one with nothing says what would fill it. A space gone is told from one that could not be read (`GET /spaces/{name}`: 404 or 503), and a
 * space removed while the page is open is told gone by whichever of its two reads finds out first. A rule is read on a clock and nothing on the stream says it was, so the page reads
 * again when the owner comes back to the tab and once a minute while it is shown, which is also what keeps "read 4 min ago" true. */
import { Suspense, lazy, useEffect, useState, type ReactNode } from "react";
import { Navigate, useParams } from "react-router-dom";

import type { SpaceBlocks, SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { built, spaceIcon, summaryLine } from "../../kernel/lib/spaces";
import { useRevision } from "../../kernel/lib/stream";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Page } from "../../kernel/ui/kit";
import { SpaceTile } from "../../kernel/ui/SpaceTile";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Asks } from "./Asks";
import { Blocks } from "./Blocks";
import { needsOf, readingOf, unfed } from "./needs";
import { ChatsTab } from "./Chats";
import { FilesBanner, useFiles, useFilesLive } from "./Documents";
import { useKnownPlugins } from "./known";
import { ASKS, useLayout } from "./layout";
import { MemoryTab } from "./Memory";
import { PluginsTab } from "./Plugins";
import { SourcesTab, useSources } from "./Sources";
import { useStartChat } from "./startChat";
import { Tabs } from "./Tabs";
import { templateName, useTemplates } from "../../kernel/ui/SpaceTemplates";
import { ADDRESS, ALL_OFF, FILL, HEAD, MINUTE, MISSING, NOTE, NO_BLOCKS, PATH, TAB_PATHS, type Tab } from "./words";

/* Radix rides this chunk (the lazy rule `ui/Sheet.tsx` states). */
const Customize = lazy(() => import("./Customize"));

/** Keyed by the name, so another space is a page of its own: the one that was open is never drawn under the address of the next while it loads. */
export default function SpacePage() {
  const { name = "", "*": tail = "" } = useParams();
  if (tail !== "" && !TAB_PATHS.includes(tail)) return <Navigate to={ADDRESS(name)} replace />;
  return <Space key={name} name={name} tab={tail === "" ? "dashboard" : (tail as Tab)} />;
}

function Space({ name, tab }: { name: string; tab: Tab }) {
  const at = `${PATH.spaces}/${encodeURIComponent(name)}`;
  /* The chats count moves with the sessions, so the row is read again when one is started or filed. */
  const sessions = useRevision("sessions");
  const space = useResource<SpaceRow>(() => api<SpaceRow>(at), [at, sessions]);
  const blocks = useResource<SpaceBlocks>(() => api<SpaceBlocks>(`${at}/blocks`).then((read) => (read ? { ...read, blocks: built(read.blocks) } : read)), [at]);
  const reloadSpace = space.reload;
  const reloadBlocks = blocks.reload;
  useEffect(() => {
    const again = () => { if (document.visibilityState === "visible") { reloadSpace(); reloadBlocks(); } };
    document.addEventListener("visibilitychange", again);
    /* A timer, not the stream: the stream has no word for a watch result. One read of two stored rows a minute, only while the tab is shown. */
    let timer = setTimeout(function tick() { again(); timer = setTimeout(tick, MINUTE); }, MINUTE);
    return () => { document.removeEventListener("visibilitychange", again); clearTimeout(timer); };
  }, [reloadSpace, reloadBlocks]);
  const missing = { ...MISSING, action: <Button to={PATH.spaces}>{MISSING.action}</Button> };
  return (
    <Loaded resource={space} read="this space" skeleton={3} missing={missing}>
      {(row) => <Body row={row} tab={tab} reload={reloadSpace} blocks={blocks} missing={missing} />}
    </Loaded>
  );
}

function Body({ row, tab, reload, blocks, missing }: {
  row: SpaceRow; tab: Tab; reload: () => void; blocks: Resource<SpaceBlocks>; missing: { title: string; hint: string; action: ReactNode };
}) {
  const layout = useLayout(row, reload);
  const chat = useStartChat(row.name);
  const sources = useSources(row.plugins);
  const files = useFiles(row);
  const plugins = useKnownPlugins();
  const templates = useTemplates();
  const [customizing, setCustomizing] = useState(false);
  const title = layout.title ?? row.manifest_title;
  /* What the blocks last said is not drawn as current once the latest read of them failed. */
  const view = blocks.error ? null : blocks.data;
  const reloadBlocks = blocks.reload;
  const changed = () => { reloadBlocks(); reload(); };
  /* A failed tile's Try again: the console reads that rule at its next pass, whatever its wait, and the blocks are read again to say so. */
  const [retrying, setRetrying] = useState<string | null>(null);
  const [retryNote, setRetryNote] = useState<string | null>(null);
  const retry = {
    busy: retrying,
    run: (rule: string) => {
      setRetrying(rule);
      setRetryNote(null);
      api(`/spaces/${encodeURIComponent(row.name)}/rules/${encodeURIComponent(rule)}/retry`, { method: "POST" })
        .catch((error: unknown) => setRetryNote(FILL.notRetried(errorText(error))))
        .finally(() => { setRetrying(null); reloadBlocks(); });
    },
  };
  const from = row.template ? `from the ${templateName(templates.data, row.template)} template` : null;
  /* A space that reads folders says what its index holds; one that does not says what its blocks last said. */
  const held = files.data && !files.error ? `${files.data.folders.length.toLocaleString()} ${files.data.folders.length === 1 ? "folder" : "folders"} · ${files.data.files.toLocaleString()} ${files.data.files === 1 ? "file" : "files"}` : null;
  /* ONE RULE FOR WHAT THE PAGE COUNTS (`needs.ts`): a widget of a plugin that is not installed is that plugin's one "Needs setup" widget, in the header's count, on the dashboard and on the Plugins tab. */
  const needs = needsOf(row, readingOf(view, plugins, layout.hide), plugins);
  const fed = view ? unfed(view, plugins) : new Set<string>();
  const shown = view ? view.blocks.filter((block) => !layout.hide.includes(block.id) && !fed.has(block.id)) : [];
  const sub = [row.files ? held : view?.summary ? summaryLine(view.summary, needs.length) : null, from].filter(Boolean).join(" · ");
  const widgets = shown.some((block) => block.feed?.startsWith("files-"));
  useFilesLive(files, sources, widgets);
  return (
    <Page title={title} subtitle={sub || undefined}
      lead={<SpaceTile icon={spaceIcon(row.icon)} hue={row.hue} size="lg" />}
      actions={<>
        {tab === "dashboard" && view ? (
          <Button line onClick={() => setCustomizing(true)}><span className="inline-flex items-center gap-1.5"><Icon name="sliders" size={14} />{HEAD.customize}</span></Button>
        ) : null}
        <Button primary busy={chat.busy} onClick={() => chat.start()}><span className="inline-flex items-center gap-1.5"><Icon name="plus" size={14} />{HEAD.chat}</span></Button>
      </>}>
      <Said text={chat.said} bad />
      <Tabs name={row.name} tab={tab} counts={{ chats: row.chats, sources: sources.data?.rows.length, plugins: plugins.countOf(row.plugins) }} />
      {tab === "chats" ? <ChatsTab name={row.name} title={title} onNew={() => chat.start()} busy={chat.busy} />
        : tab === "sources" ? <SourcesTab sources={sources} space={row} onNamed={reload} />
        : tab === "plugins" ? <PluginsTab space={row} onNamed={reload} />
        : tab === "memory" ? <MemoryTab row={row} reload={reload} />
        : (
          <>
            <Asks asks={layout.hide.includes(ASKS) ? [] : row.asks} busy={chat.busy} onAsk={chat.start} />
            {widgets && files.data ? <FilesBanner files={files.data} /> : null}
            <Loaded resource={blocks} read="this space's widgets" skeleton={3} skeletonShape="card" missing={missing}
              empty={{ ...NO_BLOCKS, action: <Button primary onClick={() => setCustomizing(true)}>{NO_BLOCKS.action}</Button> }}
              isEmpty={(read) => read.blocks.length === 0}>
              {(read) => (shown.length === 0 && needs.length === 0 && read.blocks.length > 0 ? <Empty title={ALL_OFF.title} hint={ALL_OFF.hint} />
                : <Blocks row={row} title={title} view={read} hide={layout.hide} plugins={plugins} files={files} sources={sources} chat={chat} needs={needs} retry={retry} />)}
            </Loaded>
            {!customizing ? <Said text={layout.said} bad /> : null}
            <Said text={retryNote} bad />
            <p className="m-0 mt-4 text-body italic text-fg-dimmer">{NOTE}</p>
          </>
        )}
      {customizing && blocks.data ? (
        <Suspense fallback={null}>
          <Customize row={row} view={blocks.data} layout={layout} plugins={plugins} changed={changed} onClose={() => setCustomizing(false)} />
        </Suspense>
      ) : null}
    </Page>
  );
}
