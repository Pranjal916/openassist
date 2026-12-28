/* The sources tab, as the prototype draws it: what the space's plugins read, one row each (a folder, a host, an account or a token), with a tag that says whether
 * it is connected or waiting on the owner. Nothing is kept of a source here: each row is read from the plugin that declares it (`GET /plugins/{name}`: the folders
 * it was given, the hosts its spec names, the secrets it holds), so the tab can never name a source the plugin does not have, and a row opens that plugin's page, where
 * the folder is changed and the token is given. What the button beside the list does is read from the same plugins: a plugin with a folder slot (`many`, the filesystem
 * plugin) is given another folder from the "Add a folder" sheet, and each folder it holds can be taken back from its row; a plugin installed before it could take
 * more than one folder is sent to update; and where none of the space's plugins takes folders "Add a source" opens Plugins, where a source is added with the plugin
 * that reads it. */
import { Suspense, lazy, useState } from "react";
import { Link } from "react-router-dom";

import type { IconName } from "../../kernel/ui/Icon";
import { api } from "../../kernel/lib/api";
import { installedOf } from "../../kernel/lib/spaces";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";
import type { SpaceRow } from "../../contract/wire";
import type { Mode, Plugin, PluginDetail } from "../plugins/types";
import { PATH, SOURCES } from "./words";

/* Radix rides this chunk (the lazy rule `ui/Sheet.tsx` states). */
const AddFolder = lazy(() => import("./AddFolder"));
const AddPlugin = lazy(() => import("./AddPlugin"));

/** `takeBack` is the room path of a folder the owner added to a plugin's slot, which its row can give back. */
export type Source = { key: string; icon: IconName; title: string; note: string; waiting: string | null; plugin: string; takeBack?: string };

/** What the button beside the list does, read from the space's plugins: add a folder to the first one that has a slot, else send the first that will have one after an
 *  update to Update, else add a source in Plugins. `max` is none when the plugin did not say. */
export type Add =
  | { kind: "source" }
  | { kind: "update"; plugin: string; title: string }
  | { kind: "folder"; plugin: string; title: string; ceiling: Mode; high: boolean; count: number; max: number | null };

export type Read = { rows: Source[]; add: Add };

const rowsOf = (detail: PluginDetail): Source[] => [
  /* A slot is no folder: it has a row for each folder added to it and none of its own. */
  ...(detail.files ?? []).filter((f) => !f.many).map((f): Source => ({
    key: `${detail.name}:file:${f.path}`, icon: "folder", title: f.host_dir ?? f.path, note: SOURCES.folder(detail.title, f.mode),
    waiting: f.host_dir ? null : SOURCES.needsFolder, plugin: detail.name, ...(f.slot ? { takeBack: f.path } : {}),
  })),
  ...(detail.hosts ?? []).map((host): Source => ({ key: `${detail.name}:host:${host}`, icon: "globe", title: host, note: SOURCES.host(detail.title), waiting: null, plugin: detail.name })),
  ...(detail.secrets ?? []).map((s): Source => ({
    key: `${detail.name}:secret:${s.name}`, icon: "key", title: s.name, note: SOURCES.secret(detail.title, s.kind),
    waiting: s.held ? null : s.kind === "oauth" ? SOURCES.needsSignIn : SOURCES.needsToken, plugin: detail.name,
  })),
];

const addOf = (details: PluginDetail[]): Add => {
  const holder = details.find((d) => d.files?.some((f) => f.many));
  const slot = holder?.files?.find((f) => f.many);
  if (holder && slot) {
    return { kind: "folder", plugin: holder.name, title: holder.title, ceiling: slot.ceiling, high: holder.tier?.in_force === "high",
      count: (holder.files ?? []).filter((f) => f.slot === slot.path).length, max: slot.max ?? null };
  }
  const older = details.find((d) => d.slot_on_offer);
  return older ? { kind: "update", plugin: older.name, title: older.title } : { kind: "source" };
};

/** The sources of a space's installed plugins, read once for the page: the tab's count and its rows are the same read. */
export function useSources(sources: string[]): Resource<Read> {
  return useResource<Read>(async () => {
    if (!sources.length) return { rows: [], add: { kind: "source" } };
    const all = await api<Plugin[]>("/plugins");
    const details = await Promise.all(installedOf(sources, all).map((p) => api<PluginDetail>(`/plugins/${encodeURIComponent(p.name)}`)));
    return { rows: details.flatMap(rowsOf), add: addOf(details) };
  }, [sources.join("\n")]);
}

/** The control that adds to the list: the sheet for a plugin with a slot, a way to update one that will have one, else Add a source, which names another plugin in this space
 *  (`AddPlugin`): a source is something a plugin reads, so adding one is adding the plugin that reads it. */
export function AddControl({ add, reload, space }: { add: Add; reload: () => void; space: SpaceRow }) {
  const [open, setOpen] = useState(false);
  const plus = <Icon name="plus" size={14} />;
  if (add.kind === "update") {
    return (
      <>
        <Button primary to={`${PATH.plugins}/${encodeURIComponent(add.plugin)}`}>{SOURCES.update(add.title)}</Button>
        <p className="m-0 min-w-0 flex-1 text-body text-fg-dimmer">{SOURCES.updateWhy(add.title)}</p>
      </>
    );
  }
  if (add.kind === "folder") {
    const full = add.max !== null && add.count >= add.max;
    return (
      <>
        <Button primary disabled={full} title={full && add.max !== null ? SOURCES.full(add.title, add.max) : undefined} onClick={() => setOpen(true)}>
          <span className="inline-flex items-center gap-1.5">{plus}{SOURCES.addFolder}</span>
        </Button>
        {add.max !== null ? <p className="m-0 text-body text-fg-dimmer">{full ? SOURCES.full(add.title, add.max) : SOURCES.folders(add.count, add.max)}</p> : null}
        {open ? (
          <Suspense fallback={null}>
            <AddFolder plugin={add.plugin} title={add.title} ceiling={add.ceiling} high={add.high}
              onAdded={() => { setOpen(false); reload(); }} onClose={() => setOpen(false)} />
          </Suspense>
        ) : null}
      </>
    );
  }
  return (
    <>
      <Button primary onClick={() => setOpen(true)}><span className="inline-flex items-center gap-1.5">{plus}{SOURCES.add}</span></Button>
      {open ? (
        <Suspense fallback={null}>
          <AddPlugin space={space.name} named={space.plugins} onNamed={reload} onClose={() => setOpen(false)} />
        </Suspense>
      ) : null}
    </>
  );
}

export function SourcesTab({ sources, space, onNamed }: { sources: Resource<Read>; space: SpaceRow; onNamed: () => void }) {
  const [taking, setTaking] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  /* A folder is taken back with `DELETE /plugins/{name}/folders?path=`, the route's rules and sentence, and the list is read again. */
  const takeBack = (row: Source) => {
    if (taking || !row.takeBack) return;
    setTaking(row.key);
    setSaid(null);
    api(`/plugins/${encodeURIComponent(row.plugin)}/folders?path=${encodeURIComponent(row.takeBack)}`, { method: "DELETE" })
      .then(() => sources.reload())
      .catch((e: unknown) => setSaid(SOURCES.notTakenBack(errorText(e))))
      .finally(() => setTaking(null));
  };
  return (
    <section aria-label={SOURCES.list}>
      <Loaded resource={sources} read="this space's sources" skeleton={2} skeletonShape="row" empty={{ title: SOURCES.none }}
        isEmpty={(read) => read.rows.length === 0}>
        {(read) => (
          <ul aria-label={SOURCES.list} className="card m-0 list-none overflow-hidden p-0">
            {read.rows.map((row) => (
              <li key={row.key} className="relative flex min-h-11 items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
                <Icon name={row.icon} size={18} className="shrink-0 text-fg-dimmer" />
                <div className="min-w-0 flex-1">
                  <div className="break-words font-mono text-ui font-medium text-fg">
                    <Link to={`/plugins/${encodeURIComponent(row.plugin)}`} className="text-fg no-underline after:absolute after:inset-0 hover:underline"><Shown text={row.title} /></Link>
                  </div>
                  <div className="text-body text-fg-dimmer"><Shown text={row.note} /></div>
                </div>
                <Tag tone={row.waiting ? "signal" : "neutral"}>{row.waiting ?? SOURCES.connected}</Tag>
                {row.takeBack ? (
                  /* Above the row's link, which covers the row: a tap here takes the folder back and opens nothing. */
                  <span className="relative z-10 shrink-0">
                    <Button size="xs" label={SOURCES.takeBackOf(row.title)} busy={taking === row.key} busyLabel={SOURCES.takeBack} disabled={!!taking} title={SOURCES.takeBackOf(row.title)}
                      onClick={() => takeBack(row)}>{SOURCES.takeBack}</Button>
                  </span>
                ) : null}
                <Icon name="chevron-right" size={16} className="shrink-0 text-fg-dimmer" />
              </li>
            ))}
          </ul>
        )}
      </Loaded>
      <Said text={said} bad />
      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2"><AddControl add={sources.data?.add ?? { kind: "source" }} reload={() => { sources.reload(); onNamed(); }} space={space} /></div>
      <p className="m-0 mt-2.5 text-body italic text-fg-dimmer">{SOURCES.note}</p>
    </section>
  );
}
