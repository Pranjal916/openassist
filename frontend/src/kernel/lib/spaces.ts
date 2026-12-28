/* The installed spaces, read once for the shell: the rail's Spaces group, the phone's Spaces tab and ⌘K all draw from this one list, so none can name a space the
 * others do not. A space is installed at a decided card, so the list is read again when the approvals move; a removal (`DELETE /spaces/{name}`) files no card, so a
 * removed space stays in the rail until the list is read again, and opening it says it is gone. A change of a space's layout says so (`spacesChanged`), and the
 * list is read again. A read that fails is said (`error`), never a shorter list: the rail draws it as a line in the group, whether it holds rows or none.
 * The title of a row is the one in force: the owner's name for the space where they gave one, else the manifest's (`GET /spaces`). */
import { useEffect } from "react";

import type { SpaceRow, SpaceSummary, SpaceSummaryRow } from "../../contract/wire";
import type { IconName } from "../ui/Icon";
import { api } from "./api";
import { useRevision } from "./stream";
import { useResource } from "./useResource";

export type Spaces = { rows: SpaceRow[] | null; error: string | null };

/** The one signal that a space's layout changed, so the shell reads the list again: a window event, since the page that saves it and the rail that draws it
 *  share nothing but the window. */
const CHANGED = "oa-spaces-changed";
export const spacesChanged = (): void => { window.dispatchEvent(new Event(CHANGED)); };

/** The longest name a space has: the manifest's own bound, and the owner's. */
export const TITLE_MAX = 40;

export function useSpaces(): Spaces {
  const approvals = useRevision("approvals");
  const list = useResource<SpaceRow[]>(() => api<SpaceRow[]>("/spaces").then((rows) => {
    if (!Array.isArray(rows)) throw new Error("the answer was not a list of spaces");
    return rows;
  }), [approvals]);
  const { reload } = list;
  useEffect(() => {
    window.addEventListener(CHANGED, reload);
    return () => window.removeEventListener(CHANGED, reload);
  }, [reload]);
  /* `rows` is the resource's own array, which changes only when a read lands: ⌘K's command source is registered on it. */
  return { rows: list.data, error: list.error };
}

/** A widget that is failed or stale is an ALERT, the one word for it on Today's row and in the line under a space's name; the count is the server's (`SpaceSummary.alerts`). */
export const alertsWord = (n: number): string => `${n} ${n === 1 ? "alert" : "alerts"}`;

/** "4 widgets · 3 read · 1 alert · 1 off · 1 needs setup": the line under a space's name, said from the numbers the server counted once (`GET /spaces/summary`, `SpaceBlocks.summary`) and the
 *  plugins that are not set up (`setup`, which the page knows from the checked list and adds as one widget each). */
export function summaryLine(summary: SpaceSummary, setup = 0): string {
  const widgets = summary.widgets + setup;
  const states = summary.states;
  const parts = [[states.ready, "read"], [summary.alerts, summary.alerts === 1 ? "alert" : "alerts"], [states.waiting, "not read yet"], [states.off, "off"]] as const;
  return [widgets === 1 ? "1 widget" : widgets ? `${widgets} widgets` : "No widgets", ...parts.filter(([n]) => n).map(([n, word]) => `${n} ${word}`),
    ...(setup ? [`${setup} ${setup === 1 ? "needs" : "need"} setup`] : [])].join(" · ");
}

/** What every installed space says of itself, read once (`GET /spaces/summary`): by name, a space whose blocks could not be read has no entry and is not a quiet one. */
export async function readSummaries(): Promise<Map<string, SpaceSummary>> {
  const rows = await api<SpaceSummaryRow[]>("/spaces/summary");
  if (!Array.isArray(rows)) throw new Error("the answer was not a list of spaces");
  return new Map(rows.flatMap((row) => (row.summary ? [[row.name, row.summary] as const] : [])));
}

/** The widgets and offers that are drawn and not built (a block that "waits on" a plugin the build does not have) are left out: a dashboard of placeholders reads as
 *  unfinished, so what is not built is not shown, whatever the template names. */
export const built = <T extends { waits?: unknown }>(items: T[]): T[] => (Array.isArray(items) ? items.filter((item) => !item.waits) : items);

/** The plugins a space names that are installed, as `GET /plugins` lists them: matched by the source they were asked for, or by the checked list's name. The list also carries an
 *  install that is on its way (a `job`, still installing or waiting on its card): it has no plugin behind it yet, so it is not counted. This is the ONE rule: the sources tab's rows,
 *  Today's line for the space and any count of "its plugins" read it, so a plugin that is only named is never counted as one the space has. */
export const installedOf = <T extends { name: string; source?: string; state?: string; job?: unknown }>(sources: readonly string[], all: readonly T[]): T[] =>
  sources.flatMap((source) => {
    const found = all.find((p) => p.source === source || (source.startsWith("checked:") && p.name === source.slice("checked:".length)));
    return found && found.state !== "installing" && found.job === undefined ? [found] : [];
  });

/** What a checked entry says when it cannot be installed yet ("Needs setup: add your address for apps to your lab file."): the first sentence of its blurb when that is where it begins, else null.
 *  Every place that says a plugin "needs setup" (the Marketplace, a space's widget and plugin rows, a template's picks) reads it from here, so they cannot disagree. */
export const setupSentence = (blurb: string | undefined): string | null => /^Needs setup:.*?\.(?=\s|$)/.exec(blurb ?? "")?.[0] ?? null;

/** The glyphs a manifest may name (`icon` is a name the UI draws from its own set, never a path); anything else is the group's own. */
const OWN: Record<string, IconName> = {
  server: "homelab", homelab: "homelab", user: "user", users: "users", folder: "folder", folders: "folders", doc: "doc", cpu: "cpu",
  box: "box", globe: "globe", key: "key", lock: "lock", spark: "spark", graph: "graph", clock: "clock", chat: "chat", models: "models",
  laptop: "laptop", briefcase: "briefcase", settings: "sliders", mail: "mail", book: "book",
};

export const spaceIcon = (name: string): IconName => (Object.hasOwn(OWN, name) ? OWN[name]! : "spaces");
