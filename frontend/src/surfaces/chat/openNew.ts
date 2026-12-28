/* `/chat` WITH NOTHING OPEN, at a desk, is a fresh chat (`/chat/new`), as other chat apps open: the conversations, pinned ones first, are the
 * Chats pane beside it, one click away, and nothing old is opened for the owner to read through before asking. A conversation is made by its first
 * message, so coming back to Chat finds the fresh one again rather than leaving an empty row behind each time.
 *
 * Only where the pane is drawn (1024px and up, `AUTO_CLOSE_UNDER`): a phone's `/chat` is the list itself, the place a thread's back arrow goes. And
 * never over words that were carried here — Today's ask box, the first-run step, an `?ask=` link — which `/chat` itself starts a conversation with. */
import { useEffect, useRef, useSyncExternalStore } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { api, ApiError } from "../../kernel/lib/api";
import type { SessionRow } from "../../kernel/lib/turntypes";

import { NEW_CHAT_PATH } from "./SessionRow";

/** The pinned ones, read on their own: the plain page is the newest fifty (`agent.sessions_list_default`), and a pinned chat older
 *  than those is still pinned. */
export const PINNED_READ = "/sessions?spoken_in=true&overhead=false&pinned=true";
/** As many pinned chats as one listing gives (`agent.sessions_list_max`, 500 as shipped), so every pinned chat shows, not only the newest fifty. */
export const PINNED_LIMIT = 500;

/** Every pinned conversation, whatever its age: asked for up to `PINNED_LIMIT`, and where the owner set the listing's most lower than that (a 422),
 *  the default page of them. None when they cannot be read: the plain page still lists the pinned ones it holds. */
export function readPinned(): Promise<SessionRow[]> {
  return api<SessionRow[]>(`${PINNED_READ}&limit=${PINNED_LIMIT}`)
    .catch((e: unknown) => (e instanceof ApiError && e.status === 422 ? api<SessionRow[]>(PINNED_READ) : Promise.reject(e)))
    .then((rows) => (Array.isArray(rows) ? rows : []))
    .catch(() => []);
}

/** The pane's own line: it is drawn from 64rem (1024px), and under it the page is the list. */
const WIDE = "(min-width: 64rem)";

const subscribe = (onChange: () => void): (() => void) => {
  if (typeof matchMedia !== "function") return () => {};
  const query = matchMedia(WIDE);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
};

/** Is the window wide enough for the Chats pane? Without `matchMedia` (a test) it is not, so nothing redirects there unasked. */
export const useWide = (): boolean => useSyncExternalStore(
  subscribe, () => typeof matchMedia === "function" && matchMedia(WIDE).matches, () => false);

/** Opens a fresh chat when `/chat` is drawn at a desk with nothing open, keeping the address's query (`?space=`); true until it has, so the
 *  page's empty start ("Pick a conversation") is not drawn for the moment it takes. */
export function useOpensNewChat(sessionId: string | undefined): boolean {
  const wide = useWide();
  const navigate = useNavigate();
  const { state, search } = useLocation();
  const carried = Boolean((state as { draft?: unknown; send?: unknown } | null)?.draft
    || (state as { send?: unknown } | null)?.send || new URLSearchParams(search).get("ask"));
  /* Seen once, kept until a conversation opens: `useSeededDraft` clears the carrier the moment it has read it. */
  const seeded = useRef(false);
  useEffect(() => {
    if (sessionId) seeded.current = false;
    else if (carried) seeded.current = true;
  }, [sessionId, carried]);
  const fresh = !sessionId && wide && !carried && !seeded.current;
  useEffect(() => {
    if (fresh) navigate({ pathname: NEW_CHAT_PATH, search }, { replace: true });
  }, [fresh, navigate, search]);
  return fresh;
}
