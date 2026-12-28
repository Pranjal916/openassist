/* THE HEAD of a conversation, as the prototype (v3) draws it: the name, when it was last spoken in, and the ⋯ menu. NO WATCH AND NO TRACE LINK: the helpers a turn
 * started are rows inside the conversation (`Helpers.tsx`), and the trace is Advanced's card (⌘K still opens this conversation's). The mode is the composer's (`ModeSeg`),
 * who answered and what it cost are under each answer (`Receipt`), and the Chats pane (`SessionRail`) holds New chat and the other conversations; where the pane has closed
 * (under 1024px) the arrow at the head goes back to that list, which `/chat` then draws as the page. */
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { Icon } from "../../kernel/ui/Icon";

import type { Step, Thread } from "./ThreadMenu";

const LazyMenu = lazy(() => import("./ThreadMenu"));

export function ChatHead({ title, time, thread, spaceTitle, onChanged }: {
  /** "" while an existing conversation's name has not been read. */
  title: string;
  /** When the conversation was last spoken in, in words; "" while it is being read; nothing for one not yet made. */
  time: string | null;
  /** The conversation, once it exists: what the pin mark and the ⋯ menu act on. Nothing for one not yet made. */
  thread?: Thread | null;
  /** The name of the space it is filed under, said before the time. */
  spaceTitle?: string | null;
  /** Something about it changed (renamed, pinned, filed): read it again. */
  onChanged?: () => void;
}) {
  const [menu, setMenu] = useState<Step | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState("");
  const [said, setSaid] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  /* Closing the sheet returns focus to the button that opened it, as the kit's menu does. Not on first draw, and not when it closed
     to rename: the title field has asked for the focus, and taking it back would end the rename at once. */
  useEffect(() => {
    if (wasOpen.current && !menu && !renaming) opener.current?.focus({ preventScroll: true });
    wasOpen.current = menu !== null;
  }, [menu, renaming]);
  const rename = () => {
    const next = draft.trim();
    setRenaming(false);
    if (!thread || !next || next === title) return;
    api(`/sessions/${encodeURIComponent(thread.id)}`, { method: "PATCH", body: { title: next } })
      .then(() => onChanged?.()).catch((error: unknown) => setSaid(`It was not renamed: ${error instanceof Error ? error.message : String(error)}`));
  };
  const sub = [spaceTitle, time].filter(Boolean).join(" · ");
  const noSpace = Boolean(thread && !thread.space && !spaceTitle);
  return (
    <header className="shrink-0 flex items-center gap-2 pb-3 border-b border-line">
      <Link to="/chat" aria-label="All chats" title="All chats"
        className="grid size-8 pointer-coarse:size-11 shrink-0 place-items-center rounded-sm text-fg-dimmer no-underline
                   hover:bg-surface-3 hover:text-fg min-[1024px]:hidden">
        <Icon name="back" size={16} />
      </Link>
      <div className="min-w-0 flex-1">
        {renaming ? (
          <input autoFocus value={draft} aria-label="conversation title" onChange={(event) => setDraft(event.target.value)}
            onBlur={rename}
            onKeyDown={(event) => {
              if (event.key === "Escape") setRenaming(false);
              if (event.key === "Enter" && !event.nativeEvent.isComposing) rename();
            }}
            className="h-8 w-full rounded-in border border-line-hi bg-surface px-2 text-title font-semibold text-fg" />
        ) : (
          <div className="flex min-w-0 items-center gap-2">
            {/* Focus lands here when a conversation opens (`Chat.tsx`), so a screen reader hears which one, and a keyboard
                is at the thread rather than behind the list: a target, not a tab stop. */}
            {/* A NAME NOT READ YET is no name: the line keeps its height and says nothing until the conversation's read says it. */}
            <h1 tabIndex={-1} aria-busy={title ? undefined : true} className="m-0 truncate text-title font-[650] text-fg">{title || " "}</h1>
            {thread?.pinned ? <span className="shrink-0 text-fg-dimmer"><Icon name="pin" size={14} title="Pinned" /></span> : null}
          </div>
        )}
        {/* A CONVERSATION'S LINE IS THERE FROM THE FIRST PAINT, empty while the thread is read, so the head does not grow when it arrives. */}
        {sub || time !== null ? (
          <p aria-hidden={sub || noSpace ? undefined : true} className="m-0 mt-0.5 truncate text-meta text-fg-dimmer">
            {/* A CHAT IN NO SPACE SAYS SO, with the way into one: the owner found unfiled chats confusing. */}
            {noSpace ? (
              <>
                <button type="button" onClick={() => { setSaid(null); setMenu("space"); }}
                  className="cursor-pointer border-0 bg-transparent p-0 text-meta text-brand hover:underline">Add to a space</button>
                {sub ? " · " : null}
              </>
            ) : null}
            {sub || (noSpace ? null : "\u00a0")}
          </p>
        ) : null}
        {said ? <p role="alert" className="m-0 mt-0.5 text-meta text-stop">{said}</p> : null}
      </div>
      {thread ? (
        <button ref={opener} type="button" aria-label="More for this conversation" aria-haspopup="dialog" aria-expanded={menu !== null}
          onClick={() => { setSaid(null); setMenu("menu"); }}
          className="grid size-8 pointer-coarse:size-11 shrink-0 cursor-pointer place-items-center rounded-sm border-0 bg-transparent
                     text-fg-dimmer hover:bg-surface-3 hover:text-fg">
          <Icon name="more" size={16} />
        </button>
      ) : null}
      {menu && thread ? (
        <Suspense fallback={null}>
          <LazyMenu thread={thread} start={menu} onClose={() => setMenu(null)} onChanged={() => onChanged?.()}
            onRename={() => { setDraft(title); setRenaming(true); }} />
        </Suspense>
      ) : null}
    </header>
  );
}
