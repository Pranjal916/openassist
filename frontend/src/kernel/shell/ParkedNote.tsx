/* THE PARKED VARIANT OF AN APPROVAL CARD (docs/specs/park-resume.md, "What the card says"): what a call that waited out the night adds to the card in front of the owner.
 * When it was parked and when it closes, what the run had read (and that it read something when the names were lost, never that it was clean), a tool
 * that has been turned off since (a tap would be refused), and what the agent said the last time this step was tried and did not run. Each word is the
 * sentinel's file's (`GET /parked`, the console's reader of it); the model's own account is never here. The verbs above are the card's own, and a
 * morning card's are Allow once and Deny only: it offers no "for this task", no "Always allow" and no edit, because one tap runs one step once. */
import type { ParkedCardInfo, ParkedRead } from "../../contract/wire";
import { api } from "../lib/api";
import { agoWords, closesWords, MORNING, nightOf, readLine, taskTitle } from "../lib/morning";
import { useRevision } from "../lib/stream";
import { useResource } from "../lib/useResource";
import { Shown } from "../ui/Shown";
import { Tag } from "../ui/Tag";

export function ParkedNote({ parked }: { parked: ParkedCardInfo }) {
  const moved = useRevision("approvals");
  const read = useResource<ParkedRead>(() => api<ParkedRead>("/parked"), [moved]);
  /* Off now and the last report are the file-reader's (`/parked`); a read that has not answered leaves them out and draws nothing it cannot back. */
  const card = nightOf(read.error ? null : read.data)?.cards.find((c) => c.id === parked.id);
  const now = Date.now();
  const reads = readLine({ sources: parked.sources, read_something: parked.read_something });
  return (
    <div data-testid="approval-parked" className="mt-1.5 flex flex-col gap-1">
      <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-dim">
        <Tag tone="signal">{MORNING.tag.waiting}</Tag>
        <span className="tnum">{MORNING.from(parked.task)} · {agoWords(parked.parked_ms, now)} · {closesWords(parked.expires_ms, now)}</span>
      </p>
      {reads ? (
        <p data-testid="approval-parked-read" className="m-0 text-xs text-fg-dim [overflow-wrap:anywhere]">
          {reads === "unnamed" ? MORNING.readUnnamed : (
            <>{MORNING.readNamed} {reads.names.map((name, i) => <span key={name}>{i ? ", " : ""}<span className="font-mono"><Shown text={name} /></span></span>)}
              {reads.more ? ` ${MORNING.readMore(reads.more)}` : ""}</>
          )}
        </p>
      ) : null}
      {card?.off_now ? <p data-testid="approval-parked-off" className="m-0 text-xs text-stop">{MORNING.offNow}</p> : null}
      {card?.report ? <p role="status" data-testid="approval-parked-report" className="m-0 text-xs text-stop [overflow-wrap:anywhere]"><Shown text={card.report} /></p> : null}
      <p className="m-0 text-xs text-fg-dimmer">{MORNING.once}</p>
    </div>
  );
}

export const parkedTitle = (parked: ParkedCardInfo): string => `Task · ${taskTitle(parked.task)}`;
