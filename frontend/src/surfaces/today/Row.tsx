/* One row of a list on Today: a tile, a title over its detail, a tag, and the way on. The whole row is the link. */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { ICON, ICON_ROW } from "./words";

export function Row({ to, tile, title, detail, tag }: {
  to: string; tile: ReactNode; title: string; detail: string; tag: ReactNode;
}) {
  return (
    <li className="border-t border-line first:border-t-0">
      <Link to={to} className="flex min-h-14 items-center gap-3 px-4 py-3 text-fg no-underline hover:bg-surface-2
                               active:bg-surface-3">
        {tile}
        <span className="min-w-0 flex-1">
          <span className="block text-lead font-medium [overflow-wrap:anywhere]"><Shown text={title} /></span>
          {detail ? <span className="block text-body tnum text-fg-dim [overflow-wrap:anywhere]"><Shown text={detail} /></span> : null}
        </span>
        {tag}
        <Icon name={ICON.next} size={ICON_ROW} className="text-fg-dimmer" />
      </Link>
    </li>
  );
}

/** The tile a row wears: a neutral square holding a letter or a glyph. */
export function Tile({ children }: { children: ReactNode }) {
  return (
    <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-m bg-surface-3 text-lead
                                        font-bold text-fg-dim">
      {children}
    </span>
  );
}
