/* BACKGROUND RESULTS: what a task a chat handed off came back with while its chat was not on screen. One row each, newest first, opening the chat with that task's report in view; a row goes once the chat has been on screen since
 * (`kernel/lib/backgroundResults.ts`). Nothing to say draws nothing. */
import type { Result } from "../../kernel/lib/backgroundResults";
import { Icon } from "../../kernel/ui/Icon";
import { Tag } from "../../kernel/ui/Tag";
import { Row, Tile } from "./Row";
import { ICON, ICON_NOTE, RESULTS } from "./words";

export function Results({ results, now }: { results: Result[] | null; now: number }) {
  if (!results?.length) return null;
  return (
    <section aria-label={RESULTS.title} className="mt-6">
      <h2 className="m-0 mb-3 text-title font-semibold">{RESULTS.title}</h2>
      <ul aria-label={RESULTS.title} className="card m-0 list-none overflow-hidden p-0">
        {results.map(({ session, chat, task }) => (
          <Row key={task.trace_id} to={RESULTS.path(session, task.trace_id)} tile={<Tile><Icon name={ICON.result} size={ICON_NOTE} /></Tile>}
            title={task.title || RESULTS.untitled} detail={RESULTS.detail(chat, task.ended, now)}
            tag={<Tag tone={RESULTS.tone(task.status)}>{RESULTS.tag(task.status)}</Tag>} />
        ))}
      </ul>
    </section>
  );
}
