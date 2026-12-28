/* THE BLOCK UNDER AN ANSWER THAT WAS FORKED, drawn like the subagents block beside it (`Kids.tsx`): "Forked 1 chat" and a row for each
 * conversation made from this answer, opening it. The forks come from `GET /sessions/{id}/children`; a row is the fork's own name and
 * when it was last spoken in. There is no Watch here: a fork is a conversation, not work in flight.
 */
import { Link } from "react-router-dom";

import { Icon } from "../../kernel/ui/Icon";

import type { LiveState } from "../../kernel/lib/turntypes";

import { clockOrDate } from "./SessionRow";
import { chatName } from "../../kernel/lib/chatName";

export type Fork = {
  id: string; title: string; forked_at_message: number | null; updated_ms: number | null;
  /** The last line of its last answer, and what it is doing now (`LiveState`), as the list rows read them. */
  snippet?: string | null; live?: LiveState | null;
};

export function ForksBlock({ forks }: { forks: Fork[] }) {
  if (!forks.length) return null;
  return (
    <section aria-label="Forks" data-testid="forks" className="mt-3 mb-1 overflow-hidden rounded-m border border-line bg-surface">
      <div className="flex items-center gap-2.5 px-3.5 py-2.5 text-body">
        <Icon name="fork" size={15} />
        <b className="text-ui font-[650] text-fg">Forked {forks.length} chat{forks.length === 1 ? "" : "s"}</b>
      </div>
      <ul className="m-0 list-none border-t border-line p-0">
        {forks.map((fork) => (
          <li key={fork.id} className="border-t border-line first:border-t-0">
            <Link to={`/chat/${encodeURIComponent(fork.id)}`} data-testid="fork"
              className="flex items-center gap-2.5 px-3.5 py-2.5 pointer-coarse:min-h-11 text-body text-inherit no-underline hover:bg-surface-2">
              <Icon name="chat" size={15} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-ui font-[550] text-fg">{chatName(fork.title)}</span>
                <span className="block text-fg-dimmer tnum">Forked from this answer · {clockOrDate(fork.updated_ms)}</span>
              </span>
              <Icon name="chevron-right" size={14} />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
