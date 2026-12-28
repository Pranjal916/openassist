/* A WHOLE CONVERSATION, READ TOP TO BOTTOM — `GET /sessions/{id}/trace` (`core/reads/conversation.py`).
 * Totals above, then each turn in order: the question, its steps (memory open; tool parameters and
 * output stay folded), the answer, and in the margin what the agent did: a model switch, a skipped
 * member, a card and how it closed. */
import { api } from "../../kernel/lib/api";
import { formatDuration, num, usd } from "../../kernel/lib/format";
import { kilo } from "./traceStats";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { decidedAs, type PauseDecision } from "../../kernel/shell/decisionRecords";
import { clock } from "../../kernel/ui/clock";
import { Link } from "react-router-dom";

import { Figure, Figures } from "../../kernel/ui/Figure";
import { Icon } from "../../kernel/ui/Icon";
import { Mono, Out, Page } from "../../kernel/ui/kit";
import { Markdown } from "../../kernel/ui/Markdown";
import { Loaded } from "../../kernel/ui/State";
import { deciderWords } from "./words";
import { NOT_PRICED, noPrice } from "../../kernel/lib/price";
import { notPricedOf } from "./receiptFacts";
import TimelineBody, { skipOf } from "./TimelineBody";
import { Bubble } from "./Turn";

import type {
  ConversationCard, ConversationFollowup, ConversationTrace, ConversationTurn, Trace,
} from "../../contract/wire";

/** One card in the margin: the tool, the rule, how it closed. Undecided is waiting; a row nothing
 *  vouches for reads unverified and names nobody (`decidedAs`). */
function CardNote({ card }: { card: ConversationCard }) {
  const decided = card.decided_at == null ? null : decidedAs(card as PauseDecision);
  const by = decided?.unverified || decided?.closed ? null : deciderWords(card.decided_by);
  return (
    <p className="m-0 mb-2 text-meta text-fg-dim" data-testid="margin-card">
      <span className="text-fg">{card.tool || "a tool"}</span>
      {card.rule ? <span className="text-fg-dimmer"> · {card.rule}</span> : null}
      {" · "}
      <span className={decided?.tone === "stop" ? "text-stop" : ""}>
        {decided ? decided.words : "waiting on you"}
      </span>
      {decided && !decided.unverified && card.decided_at ? ` · ${clock(card.decided_at)}` : ""}
      {by ? ` · ${by}` : ""}
      {card.critic_verdict ? (
        <span className="block text-fg-dimmer">
          critic · {card.critic_verdict}{card.critic_reason ? ` — ${card.critic_reason}` : ""}
        </span>
      ) : null}
    </p>
  );
}

function Margin({ switchedTo, run, cards }: {
  switchedTo: string | null; run: Trace | null; cards: ConversationCard[];
}) {
  const skips = (run?.steps || []).flatMap((step) => step.kind === "model_skip" ? [step] : []);
  if (!switchedTo && !skips.length && !cards.length) return null;
  return (
    <aside className="min-w-0" data-testid="margin" aria-label="what the agent did">
      {switchedTo ? <p className="m-0 mb-2 text-meta text-sent" data-testid="margin-switch">
        switched to {switchedTo}</p> : null}
      {skips.map((skip) => (
        <p key={skip.seq} className="m-0 mb-2 text-meta text-fg-dim" data-testid="margin-skip">
          skipped {skipOf(skip).model || skip.model || "a model"}
          {[skipOf(skip).status, skipOf(skip).reason].filter(Boolean).map((w) => ` · ${w}`)}
        </p>
      ))}
      {cards.map((card) => <CardNote key={card.id} card={card} />)}
    </aside>
  );
}

function Followup({ item }: { item: ConversationFollowup }) {
  return (
    <div className="mt-3 pl-3 border-l-2 border-line" data-testid="followup">
      <p className="m-0 text-meta text-fg-dimmer">{(item.kind || "then").replace(/_/g, " ")} · {clock(item.created_ms)}</p>
      {item.content ? <Markdown source={item.content} /> : null}
      {item.run ? <TimelineBody steps={item.run.steps} traceId={item.run.trace_id} live={false} unfolded /> : null}
    </div>
  );
}

/** The tasks this turn's spawns started. Each is a row nested under its spawn (`TimelineBody`) that opens its own run, so its report rows are not drawn again
 *  under the answer with its steps folded in. */
function spawnedBy(turn: ConversationTurn): Set<string> {
  const steps = [turn.run, ...turn.followups.map((item) => item.run)].flatMap((run) => run?.steps ?? []);
  return new Set(steps.flatMap((step) => (step.kind === "tool_call" ? step.subagents ?? [] : []).map((task) => task.trace_id)));
}

function Turn({ turn, switchedTo }: { turn: ConversationTurn; switchedTo: string | null }) {
  const { run } = turn;
  const nested = spawnedBy(turn);
  return (
    <section className="mb-gap grid gap-4 md:grid-cols-[minmax(0,1fr)_16rem]"
      data-testid="turn" data-turn={turn.n}>
      <div className="min-w-0">
        <p className="m-0 mb-1 flex flex-wrap items-baseline gap-x-2 text-meta text-fg-dimmer">
          <span>turn {turn.n}</span>
          <span>{clock(turn.asked.created_ms)}</span>
          {run?.model ? <span>{run.model}</span> : null}
          {run ? <Out to={`/chat/run/${encodeURIComponent(run.trace_id)}`}>this turn →</Out> : null}
        </p>
        <Bubble role="user">
          <p className="whitespace-pre-wrap m-0">{turn.asked.content}</p>
        </Bubble>
        {run ? <TimelineBody steps={run.steps} traceId={run.trace_id} live={false} unfolded /> : null}
        <Bubble role="assistant">
          {turn.answer?.content ? <Markdown source={turn.answer.content} />
            : <p className="m-0 text-fg-dim">{(run?.status || "no answer").replace(/_/g, " ")}</p>}
        </Bubble>
        {turn.followups.filter((item) => !(item.kind === "subagent" && item.trace_id && nested.has(item.trace_id)))
          .map((item) => <Followup key={item.message_id} item={item} />)}
      </div>
      <Margin switchedTo={switchedTo} run={run} cards={turn.cards} />
    </section>
  );
}

/** The model each turn switched TO: its run's model when it differs from the last turn's that has one. */
function switches(turns: ConversationTurn[]): (string | null)[] {
  let last: string | null = null;
  return turns.map((turn) => {
    const model = turn.run?.model || null;
    const switched = model && last && model !== last ? model : null;
    if (model) last = model;
    return switched;
  });
}

/** The model calls of the turns and their follow-ups that recorded no price (`kernel/lib/price.noPrice`), and those of them that recorded no place either: the totals'
 *  cost is the priced calls' sum and says nothing of these. */
function unpricedCalls(read: ConversationTrace): { unpriced: number; unpricedUnsaid: number } {
  const runs = read.turns.flatMap((turn) => [turn.run, ...turn.followups.map((followup) => followup.run)]);
  const why = runs.flatMap((run) => run?.steps ?? []).map((step) => noPrice(step));
  return { unpriced: why.filter(Boolean).length, unpricedUnsaid: why.filter((said) => said === "unsaid").length };
}

function Totals({ read }: { read: ConversationTrace }) {
  const t = read.totals;
  const counted = unpricedCalls(read);
  const free = counted.unpriced;
  const states = (["errored", "held", "stopped"] as const).filter((state) => t.states[state]).map((state) => `${num(t.states[state])} ${state}`);
  return (
    <div className="mb-5">
      <Figures testId="conversation-figures">
        <Figure value={num(t.turns)} label={[`turn${t.turns === 1 ? "" : "s"}`, `${num(t.states.answered)} answered`, ...states].join(" · ")} />
        <Figure value={num(t.taps_asked)} label={[`tap${t.taps_asked === 1 ? "" : "s"}`, `${num(t.taps_given)} given`, `${num(t.taps_denied)} denied`,
          t.closed_untapped && `${num(t.closed_untapped)} closed`, t.unverified && `${num(t.unverified)} unverified`,
          t.pending && `${num(t.pending)} waiting`].filter(Boolean).join(" · ")} />
        {/* `tokens_in` is the part not from the cache, so what the model read is that plus `cache_read`. */}
        <Figure value={`${kilo(t.tokens_in + t.cache_read)} / ${kilo(t.tokens_out)}`}
          label={`tokens read / written${t.cache_read ? ` · ${kilo(t.cache_read)} from cache` : ""}`} />
        <Figure value={<span title={notPricedOf(counted)}>{free && !t.cost ? NOT_PRICED : t.cost ? usd(t.cost) : "$0.00"}</span>}
          label={[`cost`, free && t.cost ? `${num(free)} call${free === 1 ? "" : "s"} ${NOT_PRICED}` : null,
            t.members_tried > 1 ? `${num(t.members_tried)} models tried` : null,
            `${formatDuration(t.owner_wait_ms)} waiting on you`].filter(Boolean).join(" · ")} />
      </Figures>
      {read.truncated ? (
        <p className="mt-0 mb-3 text-meta text-fg-dimmer" data-testid="truncated">
          only the newest turns are shown
        </p>
      ) : null}
    </div>
  );
}

/** Save the read as the file the owner asked for: the server's own answer, as JSON. */
function exportJson(read: ConversationTrace) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(read, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `conversation-${read.session_id.slice(0, 8)}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export default function ConversationTracePage({ sessionId }: { sessionId: string }) {
  const runs = useRevision("runs");
  const resource = useResource<ConversationTrace>(
    () => api<ConversationTrace>(`/sessions/${encodeURIComponent(sessionId)}/trace`),
    [sessionId, runs]);
  const body = (read: ConversationTrace) => {
    const switched = switches(read.turns);
    return (
      <div>
        <Totals read={read} />
        {read.turns.length ? read.turns.map((turn, i) => (
          <Turn key={turn.asked.message_id} turn={turn} switchedTo={switched[i] ?? null} />
        )) : <Mono dim>nothing has been said in this conversation yet</Mono>}
        
      </div>
    );
  };
  return (
    <>
      {/* THE WAY BACK IS ONE LINK, above the title, to the conversation (the shell draws none for this address, `BackLink`). */}
      <Link to={`/chat/${encodeURIComponent(sessionId)}`} className="mb-2.5 inline-flex w-fit items-center gap-1 self-start text-body text-fg-dim no-underline hover:text-fg">
        <Icon name="chevron-left" size={14} />Back to chat
      </Link>
      <Page title={resource.data?.title || "Conversation"} subtitle="Every turn of this conversation: what was asked, each step, the answer, and what the agent did." tabs={false}
        actions={resource.data ? (
          <button type="button" onClick={() => exportJson(resource.data!)}
            className="inline-flex h-8 pointer-coarse:h-11 cursor-pointer items-center gap-1.5 rounded-in border border-line-hi bg-surface px-3 text-ui font-[550] text-fg hover:bg-surface-2">
            <Icon name="upload" size={15} />Export JSON
          </button>
        ) : null}>
        <Loaded resource={resource}
          isEmpty={(d) => !d}
          missing={{ title: "No such conversation.", hint: "Nothing here has that id.",
                     action: <Out to="/chat">back to Chat →</Out> }}
          empty={{ title: "No such conversation.", hint: "Nothing here has that id." }}>
          {body}
        </Loaded>
      </Page>
    </>
  );
}
