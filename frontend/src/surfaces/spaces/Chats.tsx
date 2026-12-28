/* The chats tab, as the prototype draws it: the conversations filed under this space (`GET /sessions?space=`), newest first, each a row that opens it, and
 * "New chat in X" at the end of the list. A chat is filed under a space when it is started from one (`POST /sessions {space}`) or moved into it from the chat's own
 * menu; a label only, which widens nothing the chat reads. */
import { Link } from "react-router-dom";

import type { SessionRow } from "../../kernel/lib/turntypes";
import { api } from "../../kernel/lib/api";
import { clock } from "../../kernel/ui/clock";
import { when } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Loaded } from "../../kernel/ui/State";
import { CHATS } from "./words";

const ROW = "relative flex min-h-11 items-center gap-3 border-t border-line px-4 py-3 first:border-t-0";

/** A time in the list's own words: the clock for today, the date for any other day. */
const stamp = (ms: number | undefined): string => {
  if (!ms) return "";
  const start = new Date();
  start.setHours(0, 0, 0, 0);
  return ms >= start.getTime() ? clock(ms) : when(ms).split(",")[0] ?? "";
};

export function ChatsTab({ name, title, onNew, busy }: { name: string; title: string; onNew: () => void; busy: boolean }) {
  const revision = useRevision("sessions");
  const chats = useResource<SessionRow[]>(() => api<SessionRow[]>(`/sessions?spoken_in=true&overhead=false&space=${encodeURIComponent(name)}`), [name, revision]);
  const fresh = (
    <li className={ROW}>
      <button type="button" disabled={busy} onClick={onNew}
        className="inline-flex min-h-11 cursor-pointer items-center gap-3 border-0 bg-transparent p-0 text-lead font-medium text-brand disabled:cursor-default disabled:opacity-60">
        <Icon name="plus" size={16} />{CHATS.newIn(title)}
      </button>
    </li>
  );
  return (
    <section aria-label={CHATS.list}>
      <Loaded resource={chats} read="this space's chats" skeleton={3} skeletonShape="row" isEmpty={() => false}>
        {(rows) => (
          <ul aria-label={CHATS.list} className="card m-0 list-none overflow-hidden p-0">
            {rows.map((chat) => (
              <li key={chat.id} className={ROW}>
                <Icon name="chat" size={18} className="shrink-0 text-fg-dimmer" />
                <div className="min-w-0 flex-1">
                  <Link to={`/chat/${chat.id}`} className="block truncate text-lead font-medium text-fg no-underline after:absolute after:inset-0 hover:underline">{chat.title || CHATS.untitled}</Link>
                  <div className="text-body text-fg-dimmer">{CHATS.turns(chat.messages ?? 0)}</div>
                </div>
                <span className="text-body text-fg-dimmer">{stamp(chat.updated_ms)}</span>
                <Icon name="chevron-right" size={16} className="text-fg-dimmer" />
              </li>
            ))}
            {rows.length === 0 ? <li className="px-4 py-6 text-center text-body text-fg-dimmer">{CHATS.none}</li> : null}
            {fresh}
          </ul>
        )}
      </Loaded>
      <p className="m-0 mt-2.5 text-body italic text-fg-dimmer">{CHATS.note}</p>
    </section>
  );
}
