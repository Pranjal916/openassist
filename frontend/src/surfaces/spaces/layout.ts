/* A space's Customize: the blocks the owner turned off and the name they gave it, kept server-side beside the space (`PUT /spaces/{name}/layout`), so a reload,
 * another tab and another device all draw the same page. The layout comes with the space's own row, so a page never draws a block and then takes it away, and
 * a save is a PATCH of what changed (`{hide}` or `{title}`): it cannot replace what the page did not read. `hide` lists what is HIDDEN, so a block a reinstalled
 * space gains is drawn until it is turned off. A switch moves at once and goes back, with a line, when the save fails. A change tells the shell
 * (`spacesChanged`), which names the space in the rail, the phone's lists and ⌘K. */
import { useEffect, useState } from "react";

import type { SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { spacesChanged } from "../../kernel/lib/spaces";
import { notSaved } from "../../kernel/ui/feedback";

/** The hide-list's word for the quick asks: a block id is a name, and this one is not one a manifest may use for a block (`blocks.id` is `[a-z0-9-]`). */
export const ASKS = "asks:";

export type Layout = {
  hide: string[]; title: string | null; said: string | null;
  /** Turn a block (or `ASKS`) on or off. */
  toggle: (id: string, shown: boolean) => void;
  /** Name the space; an empty name, or the manifest's own, gives the manifest's back. */
  rename: (text: string) => void;
};

export function useLayout(row: SpaceRow, reload: () => void): Layout {
  const at = `/spaces/${encodeURIComponent(row.name)}/layout`;
  /* What the last save answered, until the page's own read of the row catches up with it. */
  const [saved, setSaved] = useState<SpaceRow | null>(null);
  const [moving, setMoving] = useState<string[] | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  useEffect(() => { setSaved(null); }, [row]);
  const now = (saved ?? row).layout;
  const send = (body: { hide: string[] } | { title: string }, back: () => void) => {
    setSaid(null);
    api<SpaceRow>(at, { method: "PUT", body })
      .then((answer) => { setSaved(answer); setMoving(null); reload(); spacesChanged(); })
      .catch((error: unknown) => { back(); setSaid(notSaved(error)); });
  };
  const hide = moving ?? now.hide;
  return {
    hide, title: now.title, said,
    toggle: (id, shown) => {
      const next = [...hide.filter((other) => other !== id), ...(shown ? [] : [id])];
      setMoving(next);
      send({ hide: next }, () => setMoving(null));
    },
    rename: (text) => send({ title: text.trim() }, () => {}),
  };
}
