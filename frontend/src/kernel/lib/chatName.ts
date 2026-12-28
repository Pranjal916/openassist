/* WHAT A CONVERSATION WITH NO NAME IS CALLED, once, so the list, the header, the menus, ⌘K and a space's Chats tab agree: "New chat" (the list said "untitled" and the header "Chat with OpenAssist" for the same chat).
 * A conversation is named from what was first said (`core/sessions/titles.title_from`); until then, or if nothing was, this.
 *
 * AND THE NAMES THIS PAGE HAS READ, by conversation: the Chats list and an opened thread each say what they read (`rememberTitles`), so an existing chat's head keeps its name while
 * its own read is on its way and never says "New chat" over it. Held in memory for the page's life; nothing is stored. */
import { useSyncExternalStore } from "react";

export const UNNAMED_CHAT = "New chat";

/** A conversation's name as every place says it. */
export const chatName = (title: string | null | undefined): string => (title && title.trim() ? title : UNNAMED_CHAT);

const known = new Map<string, string>();
const listeners = new Set<() => void>();

/** What a read said each conversation is called; a row with no title is one with no name yet. */
export function rememberTitles(rows: readonly { id?: string | null; title?: string | null }[]): void {
  let changed = false;
  for (const row of rows) {
    if (!row.id || known.get(row.id) === (row.title ?? "")) continue;
    known.set(row.id, row.title ?? "");
    changed = true;
  }
  if (changed) listeners.forEach((listener) => listener());
}

const subscribe = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

/** The name this page last read for the conversation `id`, as `chatName` says it, or null when it has read none. */
export function useKnownName(id: string | undefined): string | null {
  const title = useSyncExternalStore(subscribe, () => (id ? known.get(id) : undefined));
  return title === undefined ? null : chatName(title);
}
