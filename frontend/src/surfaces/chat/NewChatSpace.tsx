/* A BLANK CHAT OPENED FROM A SPACE SAYS WHICH SPACE ITS FIRST MESSAGE WILL BE FILED UNDER (`/chat/new?space=`, `lazyChat.ts`), and the owner can take it off,
 * so a link can never quietly file a message in a space. A space that is not installed is no chip: the address loses it and the chat is a plain one. */
import { useEffect } from "react";
import { useNavigate } from "react-router-dom";

import type { SpaceRow } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { NEW_CHAT_PATH } from "./SessionRow";
import { newChatSpace } from "./lazyChat";

/** The space a blank chat's first message is filed under: the address's, while the list of spaces is unread (the server refuses one that is gone,
 *  storing nothing), and none once the list says it is not installed, when the address drops it. */
export function useNewChatSpace(blank: boolean, search: string, rows: SpaceRow[] | null): { name: string; title: string } | null {
  const go = useNavigate();
  const asked = blank ? newChatSpace(search) : null;
  const row = asked ? rows?.find((r) => r.name === asked) : undefined;
  const gone = Boolean(asked && rows && !row);
  useEffect(() => { if (gone) go(NEW_CHAT_PATH, { replace: true }); }, [gone, go]);
  if (!asked || gone) return null;
  return { name: asked, title: row?.title || asked };
}

export function NewChatSpace({ title }: { title: string }) {
  const go = useNavigate();
  return (
    <p className="m-0 flex justify-center">
      <span className="chip inline-flex items-center gap-1" data-new-chat-space>
        In {title}
        <button type="button" aria-label={`Not in ${title}`} title={`Not in ${title}`} onClick={() => go(NEW_CHAT_PATH, { replace: true })}
          className="grid cursor-pointer place-items-center border-0 bg-transparent p-0 text-fg-dimmer hover:text-fg">
          <Icon name="close" size={12} />
        </button>
      </span>
    </p>
  );
}
