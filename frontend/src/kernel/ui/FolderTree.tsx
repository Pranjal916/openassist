/* The folder tree: the owner walks the folders of this machine from where the console starts them (the home, or `/home`), one level at a time
 * (`GET /folders?path=`). The list is the rooms broker's: it names only folders a plugin may be given and only their names, so what this draws is
 * what a card can accept, and the folder it starts at (and a Linux home, which holds ~/.ssh) is walked through and never taken: the broker says which with
 * `pickable`. A list that cannot be read is said in the broker's words, and the way on from it is the start, which it never refuses.
 *
 * It is the body of two sheets (the plugin page's "Pick a folder", `surfaces/plugins/FolderSheet`, and a space's "Add a folder", `surfaces/spaces/AddFolder`), so it
 * lives here: a surface does not import another. It holds no Radix and no sheet of its own; the sheet that wears it owns the buttons and reads the folder
 * the owner is in from the walk (`useFolderWalk`). */
import { useState } from "react";

import type { FolderList } from "../../surfaces/plugins/types";
import { api } from "../lib/api";
import { useResource, type Resource } from "../lib/useResource";
import { Icon } from "./Icon";
import { Failed, Skeleton } from "./State";

const ROW = "flex w-full cursor-pointer items-center gap-3 border-t border-line bg-transparent px-3 py-2.5 text-left text-ui text-fg hover:bg-surface-2 active:bg-surface-3";
const join = (dir: string, name: string) => `${dir.replace(/\/$/, "")}/${name}`;

/** A path as the tree says it: `~` for the owner's home, as the prototype draws it. The path a pick returns is always the whole one. */
const said = (list: FolderList, path: string) => (list.home && path.startsWith(list.root) ? `~${path.slice(list.root.length)}` : path);

/** The folders above `path` below `root`, each with the path that opens it: the crumbs after the root's own. */
function crumbs(root: string, path: string): { name: string; path: string }[] {
  const rest = path.startsWith(`${root}/`) ? path.slice(root.length + 1).split("/") : [];
  return rest.map((name, i) => ({ name, path: join(root, rest.slice(0, i + 1).join("/")) }));
}

/** The last part of a path: the name a sheet's button says ("Add Documents"). */
export const leaf = (path: string) => path.replace(/\/+$/, "").split("/").pop() ?? path;

export type Walk = {
  /** The answer for the path asked and no older one: none while a folder is read, or when it could not be. `list.path` is the folder the owner is in. */
  list: FolderList | null;
  found: Resource<FolderList>;
  /** The broker refused the place, or could not be asked: the way on is the start. */
  refused: boolean;
  path: string;
  setPath: (path: string) => void;
};

/** Where to open: the path already typed, or none for the start. */
export function useFolderWalk(from: string): Walk {
  const [path, setPath] = useState(from);
  const found = useResource<FolderList>(() => api<FolderList>(`/folders${path ? `?path=${encodeURIComponent(path)}` : ""}`), [path]);
  const refused = !found.loading && found.error !== null;
  return { list: found.loading || found.error ? null : found.data, found, refused, path, setPath };
}

export function FolderTree({ walk }: { walk: Walk }) {
  const { list, found, refused, path, setPath } = walk;
  return (
    <>
      <div className="overflow-hidden rounded-m border border-line">
        {found.data ? (
          <nav aria-label="folder path" className="flex flex-wrap items-center gap-x-1 gap-y-0.5 bg-surface-2 px-3 py-2.5 font-mono text-meta">
            <button type="button" className="cursor-pointer text-brand hover:underline" onClick={() => setPath(found.data!.root)}>{said(found.data, found.data.root)}</button>
            {crumbs(found.data.root, found.data.path).map((crumb) => (
              <span key={crumb.path} className="flex items-center gap-1 text-fg-dim">/
                <button type="button" className="cursor-pointer text-brand hover:underline" onClick={() => setPath(crumb.path)}>{crumb.name}</button>
              </span>
            ))}
          </nav>
        ) : null}
        <div className="max-h-[15rem] overflow-y-auto">
          {found.loading ? <div className="px-3"><Skeleton lines={4} shape="row" /></div>
            : refused ? (
              <div className="px-3">
                <Failed error={found.error!} read="that folder" retry={() => (path ? setPath("") : found.reload())} />
              </div>
            ) : list ? (
              list.folders.length ? (
                <ul aria-label="folders" className="m-0 list-none p-0">
                  {list.folders.map((name) => (
                    <li key={name}>
                      <button type="button" className={ROW} onClick={() => setPath(join(list.path, name))}>
                        <Icon name="folder" size={16} className="shrink-0 text-fg-dim" />
                        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{name}</span>
                        <Icon name="chevron-right" size={14} className="shrink-0 text-fg-dimmer" />
                      </button>
                    </li>
                  ))}
                </ul>
              ) : <p className="m-0 px-3 py-3 text-meta text-fg-dim">No folders inside.</p>
            ) : null}
        </div>
      </div>
      {list?.truncated ? <p className="m-0 mt-2 text-meta text-fg-dim">Only the first folders are listed. Type the path instead.</p> : null}
      <p className="m-0 mt-3 text-meta text-fg-dim">
        Selected: <span className="font-mono text-fg [overflow-wrap:anywhere]">{list ? said(list, list.path) : "—"}</span>
        {list && !list.pickable ? <> · open a folder inside it to pick one</> : null}
      </p>
    </>
  );
}
