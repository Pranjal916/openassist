/* New chat, at the head of the Chats pane: opens `/chat/new` (`NEW_CHAT_PATH`), a conversation not yet made. Nothing is stored until the first message is sent from there, which makes the
 * conversation and opens it at its own address (`Chat.tsx`, `startSession`, through `lazyChat.ts`), so a New chat left unsent leaves no empty row behind. Words typed before the
 * press stay in the box. A blank chat that carries a space (`?space=`) is left for a plain one. */
import { useLocation, useNavigate } from "react-router-dom";

import { Icon } from "../../kernel/ui/Icon";
import { NEW_CHAT_PATH } from "./SessionRow";

export function NewChat() {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  /* A second press while it is blank is no new history entry: Back leaves the blank chat in one step. */
  return (
    <button type="button" onClick={() => { if (pathname !== NEW_CHAT_PATH || search) navigate(NEW_CHAT_PATH); }} aria-label="New chat" title="New chat"
      className="grid size-8 pointer-coarse:size-11 shrink-0 cursor-pointer place-items-center rounded-sm border-0
                 bg-transparent text-fg-dimmer hover:bg-surface-3 hover:text-fg
                 focus-visible:outline focus-visible:outline-2 focus-visible:outline-line-hi">
      <Icon name="pen" size={16} />
    </button>
  );
}
