/* WHAT A SPACE'S DASHBOARD CANNOT DRAW YET, said once per plugin: a widget that reads a plugin that is not installed is not a widget, so the dashboard draws ONE "Needs setup" widget for that plugin with
 * a Set up button, in place of every widget of it (Proxmox's hosts and its backups are one thing to set up, not two empty cards). The plugins a space names that are not installed but could be (they are on
 * the checked list) are drawn the same way, so the dashboard, the header's count and the Plugins tab all say the same of the same plugins. A plugin the checked list does not hold (one a template names that the list
 * no longer ships) is not drawn at all: it cannot be set up from here, and a space does not list what is not installed and cannot be. Nothing is said until both lists have been read. */
import type { SpaceBlocks, SpaceRow } from "../../contract/wire";
import type { Plugins } from "./known";

export type Need = { name: string; title: string; says: string | null };

/** The plugin a source names (`checked:proxmox` is `proxmox`, a registry name its last segment). */
export const nameOf = (source: string): string => (source.split(":")[1] ?? source).split("/").pop() ?? source;

/** The plugin a block reads through its rule, or null for a block that reads none. */
const readsPlugin = (view: SpaceBlocks, id: string): string | null => {
  const block = view.blocks.find((b) => b.id === id);
  return (block?.from ? view.watch.find((w) => w.id === block.from)?.plugin : undefined) ?? null;
};

/** The blocks that read a plugin that is not installed: they are drawn as that plugin's one widget, never one by one. */
export function unfed(view: SpaceBlocks, plugins: Plugins): Set<string> {
  if (!plugins.ready) return new Set();
  return new Set(view.blocks.filter((b) => { const plugin = readsPlugin(view, b.id); return plugin !== null && !plugins.of(plugin).installed; }).map((b) => b.id));
}

/** The plugins the widgets that are not drawn read, in the order they come: what `needsOf` is told when the page holds the blocks. A widget the owner hid (`hide`) is not one. */
export const readingOf = (view: SpaceBlocks | null, plugins: Plugins, hide: readonly string[] = []): string[] =>
  view ? [...unfed(view, plugins)].filter((id) => !hide.includes(id)).flatMap((id) => readsPlugin(view, id) ?? []) : [];

/** One need for each plugin that is named (by the space or by one of its widgets: `reading`), is on the checked list and is not installed; in the order the space reaches them. */
export function needsOf(row: SpaceRow, reading: readonly string[], plugins: Plugins): Need[] {
  if (!plugins.ready) return [];
  const names = [...reading, ...row.plugins.filter((source) => source.startsWith("checked:")).map(nameOf)];
  return [...new Set(names)].flatMap((name) => {
    const known = plugins.of(name);
    return known.installed || !known.checked ? [] : [{ name, title: known.title, says: known.setup }];
  });
}
