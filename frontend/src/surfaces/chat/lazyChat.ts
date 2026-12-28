/* A NEW CHAT IS STORED BY ITS FIRST MESSAGE, NEVER BY THE PRESS. Every New chat (the pane's pen, a space's "New chat in X" and its quick
 * asks) only opens `/chat/new`, a conversation not yet made; the space it is started from rides in the address (`?space=`). The first message sent there
 * stores it with `storeNewChat`, in ONE call that carries everything it starts with (mode, model pick, space), so a call that fails stores nothing and a
 * New chat left unsent, or one whose start was refused, leaves no empty row behind. This file is the one door that POSTs `/sessions` from the bundle
 * (`tests/sessions/test_session_attribution.py` pins it). A space's page may not import a sibling surface, so `spaces/startChat.ts` writes the same
 * address itself; `tests/space-page.test.tsx` and `tests/chat-new-chat.test.tsx` pin both ends of it. */
import type { PermissionMode } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { newSessionBody } from "../../kernel/lib/attribution";

/** The space a New chat's address carries (`/chat/new?space=<name>`), or null. */
export function newChatSpace(search: string): string | null {
  return new URLSearchParams(search).get("space") || null;
}

/** What a New chat starts with: the mode its first turn goes under, a model pick (null for Auto) and the space it is filed under. */
export interface NewChatStart { mode: PermissionMode; model?: string | null; space?: string | null }

/** Store the conversation, with all it starts with, in one call: only the first message's send calls this. A refusal stores nothing. */
export function storeNewChat({ mode, model, space }: NewChatStart): Promise<{ id: string }> {
  const starts = { mode, ...(model ? { model } : {}), ...(space ? { space } : {}) };
  return api<{ id: string }>("/sessions", { method: "POST", body: { ...newSessionBody(), ...starts } });
}
