/* THE FOLDERS GROUP of the Chats pane: a heading with a + that makes a folder at once ("New folder", then "New folder 2"), then each
 * folder (a row that opens on its conversations). A folder row draws no menu of its own, as the prototype's draws none: rename and
 * remove are on a right-click, the menu key (Shift+F10) or a long press, and the toast that follows a new folder says so. A folder
 * is a place to put conversations and nothing else; removing one leaves its conversations, unfiled (`core/surfaces/folders.py`).
 * Filing is the thread menu's (`ThreadMenu.tsx`).
 */
import { lazy, Suspense, useRef, useState, type ReactNode } from "react";

import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import type { SessionRow } from "../../kernel/lib/turntypes";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import type { MenuItem } from "../../kernel/ui/Menu";
import { Toast } from "../../kernel/ui/Toast";

import { ChatGroup } from "./ChatGroup";
import { ChatRows } from "./ChatRow";
import { withKids } from "./chatGroups";
import { useLongPress } from "./longPress";

const MenuPanel = lazy(() => import("../../kernel/ui/MenuPanel"));

export type Folder = { id: number; name: string; conversations: number };

/** An empty folder still called what a new one is called is a placeholder nobody used: it is left out of the list, except the one just made or being renamed. A folder the owner named, empty or not, stays. */
const PLACEHOLDER = /^New folder( \d+)?$/i;

/** The name a new folder takes: "New folder", or the first "New folder N" no folder has (names are unique, and making one that exists
 *  would hand back the old one and say nothing). */
export function newFolderName(taken: readonly string[]): string {
  const has = new Set(taken.map((name) => name.toLowerCase()));
  let n = 1;
  let name = "New folder";
  while (has.has(name.toLowerCase())) name = `New folder ${++n}`;
  return name;
}

/** What is in one opened folder: its own read, so a folder is whole however long the pane's page is. */
function FolderChats({ folder, active }: { folder: Folder; active?: string }) {
  const revision = useRevision("sessions");
  const found = useResource<SessionRow[]>(
    () => api<SessionRow[]>(`/sessions?folder=${folder.id}&spoken_in=true&overhead=false`), [folder.id, revision]);
  if (found.error) return <p role="alert" className="m-0 px-2 py-1.5 text-meta text-stop">The folder could not be read.</p>;
  if (!found.data) return <p className="m-0 px-2 py-1.5 text-meta text-fg-dimmer">Opening…</p>;
  const rows = withKids(found.data);
  return rows.length ? <ChatRows rows={rows} active={active} />
    : <p className="m-0 px-2 py-1.5 text-meta text-fg-dimmer">No chats in this folder yet.</p>;
}

/** One folder's row: it opens or folds on a tap, and offers its verbs to a right-click, the menu key or a long press. */
function FolderRow({ folder, closed, onToggle, onOpen, editing, items }: {
  folder: Folder; closed: boolean; onToggle: () => void;
  /** Told as its verbs open, so a remove armed by an earlier opening is not still armed: a freshly opened menu is unarmed by construction. */
  onOpen: () => void;
  /** The rename field, drawn in place of the name while it is being renamed. */
  editing: ReactNode;
  items: MenuItem[];
}) {
  const row = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const [menu, setMenu] = useState(false);
  const open = () => { onOpen(); setMenu(true); };
  const hold = useLongPress(open);
  return (
    <>
      <div ref={row} {...hold}
        onContextMenu={(event) => { event.preventDefault(); open(); }}
        className="group flex items-center gap-1.5 rounded-in px-2 py-2 max-nav:py-0 pointer-coarse:py-0 hover:bg-surface-3">
        {editing ?? (
          <button ref={opener} type="button" aria-expanded={!closed} onClick={onToggle} data-testid="chat-folder"
            className="flex min-w-0 flex-1 cursor-pointer select-none items-center gap-2.5 border-0 bg-transparent p-0 text-left text-ui text-fg
                       max-nav:min-h-11 pointer-coarse:min-h-11 [-webkit-touch-callout:none]">
            <span className="shrink-0 text-fg-dimmer"><Icon name="folder" size={14} /></span>
            <span className="min-w-0 flex-1 truncate font-[550]" title={folder.name}>{folder.name}</span>
            <span className="shrink-0 text-meta tnum text-fg-dimmer">{folder.conversations}</span>
          </button>
        )}
      </div>
      {menu ? (
        <Suspense fallback={null}>
          <MenuPanel anchor={row} items={items} label={`actions for the folder ${folder.name}`}
            onClose={(restore) => { setMenu(false); if (restore) opener.current?.focus(); }} />
        </Suspense>
      ) : null}
    </>
  );
}

export function ChatFolders({ folders, unreadable = false, active, shut, fold, reload, onError }: {
  folders: Folder[];
  /** The folders could not be read: said in the group, never a shorter list. */
  unreadable?: boolean;
  active?: string;
  shut: (key: string, open?: boolean) => boolean;
  fold: (key: string, shutNow: boolean) => void;
  reload: () => void;
  onError: (what: string) => (error: unknown) => void;
}) {
  const [name, setName] = useState("");
  const [renaming, setRenaming] = useState<number | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  /* THE FOLDERS THIS PANE MADE, so a placeholder is not hidden the moment it exists (below). */
  const [made, setMade] = useState<readonly string[]>([]);

  const make = () => {
    const made = newFolderName(folders.map((folder) => folder.name));
    api("/chat-folders", { method: "POST", body: { name: made } })
      .then(() => { setMade((was) => [...was, made]); reload(); if (shut("folders")) fold("folders", true); setSaid(`Folder “${made}” added. Press and hold it, or right-click, to rename it.`); })
      .catch(onError("the folder was not made"));
  };
  const rename = (folder: Folder) => {
    const next = name.trim();
    setRenaming(null);
    if (!next || next === folder.name) return;
    api(`/chat-folders/${folder.id}`, { method: "PATCH", body: { name: next } }).then(reload).catch(onError("the folder was not renamed"));
  };
  const field = (label: string, commit: () => void, cancel: () => void) => (
    <input autoFocus value={name} aria-label={label} maxLength={60} onChange={(event) => setName(event.target.value)}
      onBlur={cancel}
      onKeyDown={(event) => {
        if (event.key === "Escape") cancel();
        if (event.key === "Enter" && !event.nativeEvent.isComposing) commit();
      }}
      className="h-8 max-nav:h-11 pointer-coarse:h-11 w-full min-w-0 rounded-in border border-line-hi bg-surface px-2 text-ui text-fg" />
  );
  const verbs = (folder: Folder): MenuItem[] => [
    { key: "rename", label: "rename", onSelect: () => { setName(folder.name); setRenaming(folder.id); } },
    { key: "delete", tone: "danger" as const, keepOpen: confirming !== folder.id,
      label: confirming === folder.id ? `remove “${folder.name}”? its chats stay` : "remove",
      onSelect: () => {
        if (confirming !== folder.id) { setConfirming(folder.id); return; }
        setConfirming(null);
        api(`/chat-folders/${folder.id}`, { method: "DELETE" }).then(reload).catch(onError("the folder was not removed"));
      } },
  ];

  const key = "folders";
  return (
    <ChatGroup name="Folders" shut={shut(key)} onToggle={() => fold(key, shut(key))}
      aside={(
        <button type="button" aria-label="New folder" onClick={make}
          className="grid size-6 max-nav:size-11 pointer-coarse:size-11 cursor-pointer place-items-center rounded-in border-0 bg-transparent text-fg-dimmer
                     hover:bg-surface-3 hover:text-fg">
          <Icon name="plus" size={14} />
        </button>
      )}>
      {unreadable ? <p role="alert" className="m-0 px-2 py-1.5 text-meta text-stop">The folders could not be read.</p> : null}
      {folders.filter((folder) => !(folder.conversations === 0 && PLACEHOLDER.test(folder.name) && !made.includes(folder.name) && renaming !== folder.id)).map((folder) => {
        const id = `f:${folder.id}`;
        const closed = shut(id, false);
        return (
          <div key={folder.id}>
            <FolderRow folder={folder} closed={closed} onToggle={() => fold(id, closed)} onOpen={() => setConfirming(null)} items={verbs(folder)}
              editing={renaming === folder.id ? field(`rename ${folder.name}`, () => rename(folder), () => setRenaming(null)) : null} />
            {closed ? null : <div className="ml-3.5"><FolderChats folder={folder} active={active} /></div>}
          </div>
        );
      })}
      {said ? <Toast message={said} onGone={() => setSaid(null)} testId="folder-toast" /> : null}
    </ChatGroup>
  );
}
