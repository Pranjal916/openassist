/* A quiet note, once, on the Spaces page: a space's memory area is now read by every chat, not walled to the space's own, and the owner may seal one on its Memory tab. It is for an owner who had
 * relied on the old default to keep health or money to its space. The owner dismisses it, and the choice is kept in this browser (a per-viewer convenience: storage can be absent or refused, and the
 * note then simply shows again). */
import { useState } from "react";
import { Link } from "react-router-dom";

import type { SpaceRow } from "../../contract/wire";
import { Button } from "../../kernel/ui/kit";
import { ADDRESS, OPENED } from "./words";

const KEY = "openassist.spaces.areas-open-note";

function seen(): boolean {
  try { return window.localStorage.getItem(KEY) === "seen"; } catch { return false; }
}

export function OpenedNote({ rows }: { rows: SpaceRow[] }) {
  const [gone, setGone] = useState(seen);
  const first = rows[0];
  if (gone || !first) return null;
  const dismiss = () => {
    try { window.localStorage.setItem(KEY, "seen"); } catch { /* it shows again next time */ }
    setGone(true);
  };
  return (
    <aside aria-label={OPENED.label} className="card mt-8 flex flex-wrap items-center gap-x-4 gap-y-2 p-4">
      <p className="m-0 min-w-[16rem] flex-1 text-body text-fg-dim">
        {OPENED.says} <Link to={`${ADDRESS(first.name)}/memory`} onClick={dismiss} className="text-brand no-underline hover:underline">{OPENED.seal}</Link>
      </p>
      <Button size="xs" onClick={dismiss}>{OPENED.dismiss}</Button>
    </aside>
  );
}
