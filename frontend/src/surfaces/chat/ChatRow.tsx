/* ONE CONVERSATION IN THE CHATS PANE, as the prototype's `ti` draws it: the name, the last line of its last answer under it, and on the
 * right the time, or a live mark while it works. Under it, as child rows (`kid`), the forks made from it, the helpers it started
 * that are going, waiting on the owner or just over, and the nights of the standing tasks it made (with a Parked tag while a card they left
 * waits): each with its icon, its name and where it stands. A helper's row opens the PARENT chat with that helper expanded (`?helper=`, see `Helpers.tsx`), a fork opens
 * the conversation it is, and a night opens its run. Nothing here fetches.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import type { SessionRow, Task, TaskRun } from "../../kernel/lib/turntypes";
import { unseenResults, useSeenMarks } from "../../kernel/lib/backgroundResults";
import { Icon } from "../../kernel/ui/Icon";
import { Tag } from "../../kernel/ui/Tag";

import { clockOrDate, LiveMark } from "./SessionRow";
import { runLine, runState, runTitle, stateOf, taskLine } from "./watchModel";
import { chatName } from "../../kernel/lib/chatName";

const ROW = `flex items-start gap-2.5 rounded-in px-2 py-2 pointer-coarse:min-h-11 text-ui leading-snug text-fg no-underline hover:bg-surface-3
             aria-[current=page]:bg-surface aria-[current=page]:shadow-[var(--shadow-1)]`;
const KID = "ml-4 border-l border-line-hi pl-2.5";

/** Said of a chat's dot: a background task it started ended, and its report has not been on screen since (`kernel/lib/backgroundResults.ts`). */
export const UNSEEN_RESULT = "A background result you have not seen";

/** `at` is when the row was last worked on as the pane files it: a conversation's own time, or its newest fork's when its forks are folded under it (`chatGroups.withKids`). */
export function ChatRow({ row, active, at }: { row: SessionRow; active?: string; at?: number }) {
  const name = chatName(row.title);
  useSeenMarks();
  const unseen = active !== row.id && unseenResults([row]).length > 0;
  return (
    <Link to={`/chat/${row.id}`} aria-current={active === row.id ? "page" : undefined} data-testid="chat-row" className={ROW}>
      <span className="min-w-0 flex-1">
        <span className="block truncate font-[550]" title={name}>{name}</span>
        {(row.match ?? row.snippet) ? <span className="mt-px block truncate text-meta text-fg-dimmer">{row.match ?? row.snippet}</span> : null}
      </span>
      {unseen ? <span role="img" aria-label={UNSEEN_RESULT} title={UNSEEN_RESULT} data-testid="chat-unseen"
        className="mt-1.5 size-2 shrink-0 rounded-full bg-brand" /> : null}
      {row.live ? <LiveMark state={row.live} compact />
        : <span className="mt-px shrink-0 text-meta tnum text-fg-dimmer">{clockOrDate(at ?? row.updated_ms)}</span>}
    </Link>
  );
}

/** The right edge of a child row: a pulse while it works, a tag where it waits on the owner or failed, the time otherwise. */
function KidMark({ state, at }: { state: ReturnType<typeof stateOf> | "parked"; at: number | null | undefined }) {
  if (state === "parked") return <Tag tone="signal">Parked</Tag>;
  if (state === "running") return <span role="img" aria-label="Running" className="working-pulse mt-1.5 size-2 shrink-0 rounded-full bg-brand" />;
  if (state === "waiting") return <Tag tone="signal">Waiting</Tag>;
  if (state === "failed" || state === "stopped") return <Tag tone="stop">{state === "failed" ? "Failed" : "Stopped"}</Tag>;
  return <span className="mt-px shrink-0 text-meta tnum text-fg-dimmer">{clockOrDate(at)}</span>;
}

function Kid({ to, icon, title, line, mark, testId }: {
  to: string; icon: "fork" | "bot" | "tasks"; title: string; line: string | null | undefined; mark: React.ReactNode; testId: string;
}) {
  return (
    <Link to={to} data-testid={testId} className={`${ROW} ${KID}`}>
      <span className="mt-0.5 shrink-0 text-fg-dimmer"><Icon name={icon} size={14} /></span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-body font-[500]" title={title}>{title}</span>
        {line ? <span className="mt-px block truncate text-meta text-fg-dimmer">{line}</span> : null}
      </span>
      {mark}
    </Link>
  );
}

/** A fork under its parent: it opens the conversation it is. */
export function ForkRow({ fork }: { fork: SessionRow }) {
  const state = fork.live === "paused" ? "waiting" : fork.live ? "running" : "done";
  return <Kid testId="chat-fork" to={`/chat/${encodeURIComponent(fork.id)}`} icon="fork"
              title={chatName(fork.title)} line={fork.snippet} mark={<KidMark state={state} at={fork.updated_ms} />} />;
}

/** A helper under the conversation that started it: its row opens that conversation with the helper expanded. */
export function TaskRow({ task, parent }: { task: Task; parent: string }) {
  return <Kid testId="chat-task" to={`/chat/${encodeURIComponent(parent)}?helper=${encodeURIComponent(task.trace_id)}`} icon="bot"
              title={task.title || "a helper"} line={taskLine(task)} mark={<KidMark state={stateOf(task.status)} at={task.ended ?? task.started} />} />;
}

/** A night of a standing task this conversation made: "Task run: Nightly backup check", parked while a card it left waits. It opens the run. */
export function RunRow({ run }: { run: TaskRun }) {
  return <Kid testId="chat-run" to={`/chat/run/${encodeURIComponent(run.trace_id)}`} icon="tasks"
              title={runTitle(run)} line={runLine(run)} mark={<KidMark state={runState(run)} at={run.ended ?? run.started} />} />;
}

/** How many forks of one conversation are drawn before they fold behind a count: one row of forks is the count's own height, so a lone fork is just drawn. */
const FORKS_UNFOLDED = 1;
export const forksWord = (n: number): string => `${n} ${n === 1 ? "fork" : "forks"}`;

/** THE FORKS FOLD UNDER THEIR PARENT BEHIND A COUNT, shut until tapped. A fork at work or open
 *  on screen is never folded away; the rest are, newest first once opened. The fold is this pane's, not kept across a reload. */
function Forks({ parent, kids, active }: { parent: string; kids: SessionRow[]; active?: string }) {
  const [open, setOpen] = useState(false);
  const always = kids.filter((kid) => kid.live || kid.id === active);
  const rest = kids.filter((kid) => !always.includes(kid));
  if (rest.length <= FORKS_UNFOLDED) return <>{kids.map((kid) => <ForkRow key={kid.id} fork={kid} />)}</>;
  return (
    <>
      {(open ? kids : always).map((kid) => <ForkRow key={kid.id} fork={kid} />)}
      <div className="ml-4 border-l border-line-hi">
        <button type="button" aria-expanded={open} data-testid="chat-forks" data-parent={parent} onClick={() => setOpen(!open)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-in border-0 bg-transparent px-2 py-1.5 pl-2.5 text-left text-meta text-fg-dimmer
                     hover:bg-surface-3 hover:text-fg pointer-coarse:min-h-11">
          <Icon name={open ? "chevron-down" : "chevron-right"} size={14} className="shrink-0" />
          <span className="min-w-0 flex-1">{open ? `Fold ${forksWord(rest.length)}` : forksWord(rest.length)}</span>
        </button>
      </div>
    </>
  );
}

/** A conversation, then the forks made from it (folded behind a count past one), the tasks it started and the nights of the tasks it made, set under it. */
export function ChatRows({ rows, active }: { rows: { session: SessionRow; kids: SessionRow[]; tasks: Task[]; runs?: TaskRun[]; latest?: number }[]; active?: string }) {
  return (
    <>
      {rows.map(({ session, kids, tasks, runs, latest }) => (
        <div key={session.id}>
          <ChatRow row={session} active={active} at={latest} />
          <Forks parent={session.id} kids={kids} active={active} />
          {tasks.map((task) => <TaskRow key={task.trace_id} task={task} parent={session.id} />)}
          {(runs ?? []).map((run) => <RunRow key={run.trace_id} run={run} />)}
        </div>
      ))}
    </>
  );
}
