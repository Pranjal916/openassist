/* The owner arranges a space's blocks: add one of those the build offers (`GET /spaces/{name}/blocks/catalog`), take one off the page, or move one (`PUT /spaces/{name}/blocks`
 * with `{add}`, `{remove}` or `{order}`). The server keeps the arrangement beside the template's own, so a reload, another tab and another device draw the same page; each change
 * answers by reading the page's blocks again. A refusal is shown as the route's sentence and nothing on the page moves in advance of it. */
import { useState } from "react";

import type { SpaceBlocks, SpaceOffers } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { built, spacesChanged } from "../../kernel/lib/spaces";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import { errorText } from "../../kernel/ui/feedback";
import { CUSTOMIZE } from "./words";

export type Arrange = {
  offers: Resource<SpaceOffers>;
  /** The id of the block being changed, or none. */
  busy: string | null;
  said: string | null;
  add: (id: string) => void;
  remove: (id: string) => void;
  /** One place toward the top (-1) or the bottom (1). */
  move: (id: string, step: -1 | 1) => void;
};

export function useArrange(name: string, view: SpaceBlocks, changed: () => void): Arrange {
  const at = `/spaces/${encodeURIComponent(name)}`;
  const offers = useResource<SpaceOffers>(() => api<SpaceOffers>(`${at}/blocks/catalog`).then((read) => (read ? { ...read, offers: built(read.offers) } : read)), [at, view.blocks.map((b) => b.id).join("\n")]);
  const [busy, setBusy] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const send = (id: string, body: object) => {
    if (busy) return;
    setBusy(id);
    setSaid(null);
    api<SpaceBlocks>(`${at}/blocks`, { method: "PUT", body })
      .then(() => { changed(); spacesChanged(); })
      .catch((error: unknown) => setSaid(CUSTOMIZE.notAdded(errorText(error))))
      .finally(() => setBusy(null));
  };
  const ids = view.blocks.map((b) => b.id);
  return {
    offers, busy, said,
    add: (id) => send(id, { add: id }),
    remove: (id) => send(id, { remove: id }),
    move: (id, step) => {
      const from = ids.indexOf(id);
      const to = from + step;
      if (from < 0 || to < 0 || to >= ids.length) return;
      const next = [...ids];
      next.splice(to, 0, next.splice(from, 1)[0]!);
      send(id, { order: next });
    },
  };
}
