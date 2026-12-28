/* WATCH, as the prototype's page draws it (`#/watch/<id>`): a way back to the chat, "Watch" with its one line, the chat's child sessions
 * as a column (the parent first, then each fork, each background task and each night of a standing task the chat made, with where it stands), and beside it the one picked, with what
 * it is doing, what it has cost, a bar once it has ended, and a log whose lines each carry the sentinel's verdict.
 *
 * ITS ADDRESS IS THE CHAT'S, `/chat/<id>/watch/<child>`, and the child is a task's trace id or a fork's conversation id, so a reload
 * lands on the same child. Every figure is read: the children are `GET /sessions/{id}/children` (`children.ts`), a task's log is its own
 * trace (`useWatchedSteps`, which follows it live while it runs), and its scope is the parent run's subagent read. A running task's
 * progress, and any budget, are not known to the server, so neither is drawn (`watchModel.ts`).
 */
import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";

import type { IconName } from "../../contract/icons";
import type { SubagentNode, SubagentTree } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { MORNING, nightOf } from "../../kernel/lib/morning";
import { useRevision } from "../../kernel/lib/stream";
import type { SessionDetail } from "../../kernel/lib/turntypes";
import { useParked } from "../../kernel/lib/useParked";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Page } from "../../kernel/ui/kit";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";

import { useChildren } from "./children";
import { clockOrDate } from "./SessionRow";
import { chosen, forkLog, nodesOf, runTitle, stamp, taskLog, type LogLine, type WNode } from "./watchModel";
import { useWatchedSteps } from "./WatchDetail";
import { traceRows } from "./traceRows";

const ICON: Record<WNode["kind"], IconName> = { task: "bot", fork: "fork", run: "tasks" };
const BTN = "inline-flex h-8 pointer-coarse:h-11 shrink-0 cursor-pointer items-center gap-1.5 rounded-in px-3 text-ui font-[550] no-underline";
const LINE_BTN = `${BTN} border border-line-hi bg-surface text-fg hover:bg-surface-2`;
const PRIMARY_BTN = `${BTN} border-0 bg-brand text-brand-ink hover:bg-brand-2`;

/** The right edge of a node: a pulse while it works, a tag where there is something to say. */
function Mark({ node }: { node: WNode }) {
  if (node.state === "running") return <span role="img" aria-label="Running" className="working-pulse mt-1.5 size-2 shrink-0 rounded-full bg-brand" />;
  if (node.state === "parked") return <Tag tone="signal">Parked</Tag>;
  if (node.state === "waiting") return <Tag tone="signal">Waiting</Tag>;
  if (node.state === "failed") return <Tag tone="stop">Failed</Tag>;
  if (node.state === "stopped") return <Tag tone="stop">Stopped</Tag>;
  return node.kind === "task" || node.kind === "run" ? <Tag>Done</Tag> : null;
}

function NodeLink({ node, on, root }: { node: WNode; on: boolean; root: string }) {
  return (
    <Link to={`/chat/${encodeURIComponent(root)}/watch/${encodeURIComponent(node.id)}`} aria-current={on ? "true" : undefined} data-testid="watch-node"
      className="ml-4 flex items-start gap-2.5 rounded-in px-2.5 py-2.5 pointer-coarse:min-h-11 text-inherit no-underline hover:bg-surface-2 aria-[current=true]:bg-brand-soft">
      <span className="mt-0.5 shrink-0 text-fg-dimmer"><Icon name={ICON[node.kind]} size={14} /></span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-ui font-[600] text-fg">{node.title}</span>
        <span className="line-clamp-2 break-words text-meta text-fg-dimmer">{node.line}</span>
      </span>
      <Mark node={node} />
    </Link>
  );
}

/** One line of the log: its time, what happened, and the verdict. A line still going is tinted. */
function Line({ line }: { line: LogLine }) {
  return (
    <div data-testid="watch-line"
      className={`grid grid-cols-[3.25rem_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5 border-t border-line px-4 py-2 text-body
                  max-[36rem]:grid-cols-[3.25rem_minmax(0,1fr)] ${line.live ? "bg-brand-soft" : ""}`}>
      <span className="tnum text-fg-dimmer">{stamp(line.at) || (line.live ? "now" : "")}</span>
      <span className="min-w-0 break-words text-fg">{line.text}</span>
      <span title="The safety check's verdict and rule" className={`text-meta max-[36rem]:col-start-2 ${line.stop ? "text-stop" : line.wait ? "text-signal" : "text-fg-dimmer"}`}>{line.verdict}</span>
    </div>
  );
}

/** Stop, for a task still going or waiting: the run's own cancel, which ends it at its next step. The words say what happened. */
function Stop({ trace }: { trace: string }) {
  const [said, setSaid] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  return (
    <>
      <button type="button" disabled={asking} className={LINE_BTN} onClick={() => {
        setAsking(true);
        api(`/runs/${encodeURIComponent(trace)}/cancel`, { method: "POST" })
          .then(() => setSaid("Asked to stop. It ends at its next step."))
          .catch((error: unknown) => { setAsking(false); setSaid(`It did not stop: ${error instanceof Error ? error.message : String(error)}`); });
      }}><Icon name="stop" size={14} />Stop</button>
      {said ? <span role="status" className="basis-full text-meta text-fg-dimmer">{said}</span> : null}
    </>
  );
}

/** The detail's head: the name, where it stands in one line, and the one thing that can be done about it. */
function Head({ title, line, action }: { title: string; line: string; action: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3 px-4 py-3.5">
      <div className="min-w-[11rem] flex-1">
        <div className="font-[650] text-fg">{title}</div>
        <div className="text-body text-fg-dimmer">{line}</div>
      </div>
      {action}
    </div>
  );
}

/** Full, and only for a task that finished: how far a running one has got is not known, so it has no bar. */
function Bar() {
  return (
    <div className="px-4 pb-3" aria-hidden="true">
      <div className="h-[5px] overflow-hidden rounded-[3px] bg-surface-3"><b className="block h-full w-full rounded-[3px] bg-brand" /></div>
    </div>
  );
}

function TaskDetail({ node, root }: { node: WNode; root: string }) {
  const task = node.task!;
  const runs = useRevision("runs");
  const tree = useResource<SubagentTree>(
    () => (task.parent_trace_id ? api<SubagentTree>(`/runs/${encodeURIComponent(task.parent_trace_id)}/subagents`) : Promise.reject(new Error("no parent run"))),
    [task.parent_trace_id, task.status, runs]);
  const known: SubagentNode | null = tree.data?.subagents.find((n) => n.trace_id === task.trace_id) ?? null;
  const { steps } = useWatchedSteps(task.trace_id, task.status);
  const log = taskLog(steps ?? [], steps ? traceRows(steps, "quiet").rows : [], known, node.state === "running");
  const state = node.state === "running" ? "Running now" : node.state === "waiting" ? "Waiting for you" : node.state === "done" ? "Finished"
    : node.state === "stopped" ? "Stopped" : "Ended without its answer";
  const line = [state, task.cost ? `$${task.cost.toFixed(3)} spent` : null].filter(Boolean).join(" · ");
  const open = node.state === "running" || node.state === "waiting";
  return (
    <>
      <Head title={node.title} line={line}
        action={node.state === "waiting"
          ? <Link to={`/chat/${encodeURIComponent(root)}`} className={PRIMARY_BTN}>See the card</Link>
          : open ? <Stop trace={task.trace_id} /> : null} />
      {node.state === "done" ? <Bar /> : null}
      {steps === null ? <p className="m-0 border-t border-line px-4 py-3 text-body text-fg-dimmer">Reading its log…</p>
        : steps === undefined ? <p role="alert" className="m-0 border-t border-line px-4 py-3 text-body text-stop">Its log could not be read.</p>
          : log.map((one) => <Line key={one.key} line={one} />)}
      {node.state === "waiting" && known?.pending_card
        ? <p className="m-0 border-t border-line px-4 py-3 text-body text-fg-dimmer">Waiting on: {known.pending_card.preview}. Its card is in the chat.</p> : null}
    </>
  );
}

/** A night of a standing task this chat made: the prototype's header ("Finished · 1 step parked for you", then "See morning card" to the card that waits),
 *  and its log, whose last line is the step the sentinel kept for the morning. The card is found by the run, in the sentinel's own list. */
function RunDetail({ node }: { node: WNode }) {
  const run = node.run!;
  const { steps } = useWatchedSteps(run.trace_id, run.status);
  const night = nightOf(useParked().parked.data);
  const card = (night?.cards ?? []).find((c) => c.run_trace === run.trace_id);
  // A step kept for the morning is amber only while the card for it waits: once it was dealt with it is history, and amber is for the owner's turn.
  const log = taskLog(steps ?? [], steps ? traceRows(steps, "quiet").rows : [], null, node.state === "running")
    .map((one) => (one.wait && run.parked.open === 0 ? { ...one, wait: false } : one));
  const kept = MORNING.runLine(run.parked.open, Math.max(run.parked.total - run.parked.open, 0));
  const state = node.state === "running" ? "Running now" : kept ?? (node.state === "waiting" ? "Waiting for you" : node.state === "done" ? "Finished"
    : node.state === "stopped" ? "Stopped" : "Ended without its answer");
  const line = [state, run.cost ? `$${run.cost.toFixed(3)} spent` : null, run.started ? clockOrDate(run.started) : null].filter(Boolean).join(" · ");
  const going = node.state === "running";
  return (
    <>
      <Head title={runTitle(run)} line={line}
        action={node.state === "parked"
          ? <Link to={card?.approval_id ? `/approvals?card=${card.approval_id}` : "/today"} data-testid="see-morning-card" className={PRIMARY_BTN}>{MORNING.seeCard}</Link>
          : going ? <Stop trace={run.trace_id} /> : null} />
      {node.state === "done" || node.state === "parked" ? <Bar /> : null}
      {steps === null ? <p className="m-0 border-t border-line px-4 py-3 text-body text-fg-dimmer">Reading its log…</p>
        : steps === undefined ? <p role="alert" className="m-0 border-t border-line px-4 py-3 text-body text-stop">Its log could not be read.</p>
          : log.map((one) => <Line key={one.key} line={one} />)}
    </>
  );
}

function ForkDetail({ node, chat }: { node: WNode; chat: SessionDetail | null }) {
  const fork = node.fork!;
  const answers = (chat?.messages ?? []).filter((m) => m.role === "assistant" && !m.kind);
  const at = answers.findIndex((m) => m.id === fork.forked_at_message);
  const log = forkLog(fork, at >= 0 ? at + 1 : null, chat?.space ?? null);
  return (
    <>
      <Head title={node.title} line={`Its own chat · ${clockOrDate(fork.updated_ms)}`}
        action={<Link to={`/chat/${encodeURIComponent(fork.id)}`} className={PRIMARY_BTN}>Open chat</Link>} />
      {log.map((one) => <Line key={one.key} line={one} />)}
    </>
  );
}

export default function WatchPage() {
  const { sessionId = "", node: asked } = useParams<{ sessionId: string; node?: string }>();
  const chat = useResource<SessionDetail>(() => api<SessionDetail>(`/sessions/${encodeURIComponent(sessionId)}`), [sessionId]);
  const children = useChildren(sessionId);
  const nodes = nodesOf(children.data ?? { forks: [], tasks: [], task_runs: [] });
  const open = chosen(nodes, asked);
  const title = chat.data?.title || "this chat";
  return (
    <>
      {/* THE CRUMB IS ABOVE THE HEAD, as the prototype draws it, and names the chat it goes back to. */}
      <Link to={`/chat/${encodeURIComponent(sessionId)}`} data-testid="back-to-chat"
        className="mb-3 inline-flex min-h-8 pointer-coarse:min-h-11 w-fit items-center gap-1.5 text-ui font-[550] text-fg-dim no-underline hover:text-fg">
        <Icon name="back" size={14} />{title}
      </Link>
      <Page title="Watch" subtitle="Child sessions of this chat: what each one is doing, under the parent's grants and budget." tabs={false}>
        <Loaded resource={chat} isEmpty={(d) => !d || !d.id}
          missing={{ title: "No such chat.", hint: "Nothing here has that id.", action: <Link to="/chat">Back to Chat</Link> }}
          empty={{ title: "No such chat.", hint: "Nothing here has that id." }}>
          {() => (
            <div className="flex max-w-[60rem] flex-col gap-4">
              <Loaded resource={children} isEmpty={() => nodes.length === 0} empty={{ title: "No child sessions.", hint: "A fork, work this chat starts in the background, and the nights of a task made here show up here." }}>
                {() => (
                  <div className="grid grid-cols-1 items-start gap-4 min-[54rem]:grid-cols-[18.75rem_minmax(0,1fr)]">
                    <nav aria-label="Child sessions" className="min-w-0 rounded-l bg-surface p-2 shadow-rest">
                      <Link to={`/chat/${encodeURIComponent(sessionId)}`} className="flex items-start gap-2.5 rounded-in px-2.5 py-2.5 pointer-coarse:min-h-11 text-inherit no-underline hover:bg-surface-2">
                        <span className="mt-0.5 shrink-0 text-fg-dimmer"><Icon name="chat" size={14} /></span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-ui font-[600] text-fg">{title}</span>
                          <span className="block text-meta text-fg-dimmer">Parent chat</span>
                        </span>
                      </Link>
                      {nodes.map((n) => <NodeLink key={n.id} node={n} on={n.id === open?.id} root={sessionId} />)}
                    </nav>
                    <div className="min-w-0">
                      <section aria-label={open ? `What ${open.title} is doing` : "Child session"} className="overflow-hidden rounded-l bg-surface shadow-rest" data-testid="watch-detail">
                        {open ? (open.kind === "task" ? <TaskDetail key={open.id} node={open} root={sessionId} />
                          : open.kind === "run" ? <RunDetail key={open.id} node={open} /> : <ForkDetail key={open.id} node={open} chat={chat.data} />)
                          : <Empty title="No child sessions." />}
                      </section>
                      <p className="m-0 mt-2.5 text-meta text-fg-dimmer">Children can&apos;t widen what the parent may do. Their writes ask in the parent&apos;s chat.</p>
                    </div>
                  </div>
                )}
              </Loaded>
            </div>
          )}
        </Loaded>
      </Page>
    </>
  );
}
