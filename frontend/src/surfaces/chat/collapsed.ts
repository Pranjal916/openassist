/* WHICH GROUPS OF THE CHATS PANE THE OWNER FOLDED, kept in this browser so a fold survives a reload. A per-viewer convenience and
 * nothing more: storage can be absent, full or refused (a private window, blocked site data), and the pane then simply opens every
 * group, which is the right thing to show without a memory of the owner's.
 */
import { useCallback, useState } from "react";

const KEY = "openassist.chats.folded";

function read(): Record<string, boolean> {
  try {
    const raw = JSON.parse(window.localStorage.getItem(KEY) || "{}") as unknown;
    return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, boolean>) : {};
  } catch {
    return {};
  }
}

export function useFolded(): [(key: string, open?: boolean) => boolean, (key: string, shutNow: boolean) => void] {
  const [folded, setFolded] = useState<Record<string, boolean>>(read);
  /** Is the group shut: the owner's own choice, else `open` (a group drawn shut until opened, such as a folder). */
  const shut = (key: string, open = true) => (key in folded ? folded[key] === true : !open);
  const toggle = useCallback((key: string, shutNow: boolean) => setFolded((was) => {
    const next = { ...was, [key]: !shutNow };
    try { window.localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* the fold lasts until the page is left */ }
    return next;
  }), []);
  return [shut, toggle];
}
