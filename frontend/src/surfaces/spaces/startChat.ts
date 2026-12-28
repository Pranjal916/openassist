/* A new chat from a space opens `/chat/new?space=<name>`, a conversation not yet made: nothing is stored on the press. The first message sent there stores
 * it, filed under the space (`surfaces/chat/lazyChat.ts`, the one door that POSTs `/sessions`; a surface may not import a sibling, so the address is
 * written here in the shape `newChatSpace` reads). A quick ask's words go into its composer as a draft, never sent (`useSeededDraft` reads router
 * state `draft`). */
import { useNavigate } from "react-router-dom";

export function useStartChat(space: string): { start: (draft?: string) => void; busy: boolean; said: string | null } {
  const go = useNavigate();
  const start = (draft?: string) => go(`/chat/new?space=${encodeURIComponent(space)}`, draft ? { state: { draft } } : undefined);
  /* Nothing is awaited and nothing can fail on the press: `busy` and `said` stay for the page's buttons and their line. */
  return { start, busy: false, said: null };
}
