/* The agents roster — the principals around the one door (`agents.door`), a section of
 * Settings › Security. Fixed roles, fixed scopes, fixed boxes: it only SHOWS them. There is no
 * switch, no checkbox and no button that changes an agent; a card is a link to its page
 * (`/advanced/agents/<name>`), and the one header control goes to the record of what crossed.
 *
 * Every figure is `GET /agents`'s and a field the server could not source is a dash. The
 * count in the heading is the response's: a role with no code has no card, so it is not
 * counted. Held is the runs read's own `waiting` count.
 *
 * The cards stack in the settings column and go two across where the column is wide enough
 * (a container query, not the window: the column is narrower than the window by the rail).
 */
import { Link } from "react-router-dom";

import { api } from "../../../kernel/lib/api";
import { num } from "../../../kernel/lib/format";
import { agoWords } from "../../../kernel/lib/morning";
import { useRevision, useStream } from "../../../kernel/lib/stream";
import { useResource } from "../../../kernel/lib/useResource";
import type { Resource } from "../../../kernel/lib/useResource";
import { Icon } from "../../../kernel/ui/Icon";
import { Button } from "../../../kernel/ui/kit";
import { Mark } from "../../../kernel/ui/Mark";
import { Loaded } from "../../../kernel/ui/State";
import AgentDetail from "./AgentDetail";
import { AnalystPanel, FindingsCard, useAnalyst } from "./Analyst";
import { Dash } from "./parts";
import type { Chain, Principal, Roster, RunsRead } from "./types";
import { headline, iconOf, lastRunText, modelWords, networkWords, reachWords, stamp, stateOf } from "./words";

function AgentCard({ p, held }: { p: Principal; held: number | null }) {
  const [mark, words] = stateOf(p, held);
  return (
    <Link to={`/advanced/agents/${p.name}`} aria-label={p.title}
      className="card card-lift flex flex-col gap-2 px-4 pt-3.5 pb-3 text-fg no-underline">
      <header className="flex items-center gap-2.5">
        <span className="grid size-[2.125rem] shrink-0 place-items-center rounded-[0.625rem]
                         border border-line bg-surface-2 text-fg">
          <Icon name={iconOf(p.name)} size={18} />
        </span>
        <div className="min-w-0 grow">
          <b className="block text-title font-bold">{p.title}</b>
          <small className="flex items-center gap-1.5 text-meta text-fg-dim">
            <Mark size={12} state={mark} /> {words}
          </small>
        </div>
      </header>
      <p className="m-0 text-lead text-fg-dim">{p.role}</p>
      <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-[0.1875rem] text-body">
        {([["Reach", reachWords(p.reaches.files)], ["Model", modelWords(p)], ["Keys", "None"], ["Network", networkWords(p.reaches.network)]] as const)
          .map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-fg-dimmer">{label}</dt>
              <dd className="m-0 text-fg"><Dash value={value} /></dd>
            </div>
          ))}
      </dl>
      <p className="m-0 flex items-start gap-1.5 rounded-sm bg-surface-2 px-2 py-1.5 text-meta text-fg-dim">
        <Icon name="lock" size={12} className="mt-0.5" /><span>May never {p.never}</span>
      </p>
      <footer className="border-t border-line pt-2 text-meta text-fg-dimmer">
        <span className="block truncate">{p.last_run ? lastRunText(p) : "No run recorded yet"}</span>
      </footer>
    </Link>
  );
}

/** The check runs once a day (`verify-chain`), so its time is said as an age ("14h ago"), with the clock time in the title; one over a day and a half old is
 *  said to be overdue and not as verified, since "verified Jan 6" under a card that is read on Jan 8 claims more than the check has done. */
const OVERDUE_MS = 36 * 3_600_000;
function chainWords(chain: Chain): [string, string, string] {
  if (!chain) return ["—", "audit log not checked yet", ""];
  const age = Date.now() - chain.checked_ms;
  return [agoWords(chain.checked_ms, Date.now()),
          chain.breaks.length ? `audit log broken · ${chain.breaks.length}` : age > OVERDUE_MS ? "audit check is overdue" : "audit log verified",
          `Last checked ${stamp(chain.checked_ms)}`];
}

/** The sentinel, which every call goes through, and you at the end of it: one card, and its day. */
function TheDoor({ roster, cards }: { roster: Roster; cards: number | null }) {
  const [checked, chainLabel, checkedAt] = chainWords(roster.door.chain);
  return (
    <div className="card flex flex-col gap-3 px-4 py-3.5">
      <Link to="/advanced/agents/sentinel" className="flex items-center gap-2.5 text-fg no-underline">
        <Icon name="approvals" size={20} />
        <span>
          <b className="block text-title font-bold">The safety check</b>
          <small className="text-meta text-fg-dim">Not a model: it decides every call, and refuses when it cannot decide.</small>
        </span>
      </Link>
      <div className="grid grid-cols-3 gap-2 text-meta">
        <div>
          <b className="num block font-mono text-lead font-medium">
            {roster.door.decisions_today === null ? "—" : num(roster.door.decisions_today)}
          </b>
          <small className="text-fg-dimmer">decisions today</small>
        </div>
        <div>
          <b title={checkedAt || undefined} className="num block font-mono text-lead font-medium">{checked}</b>
          <small className="text-fg-dimmer">{chainLabel}</small>
        </div>
        <div>
          <b className="num block font-mono text-lead font-medium">{cards === null ? "—" : `${cards} waiting`}</b>
          <small className="text-fg-dimmer">every card comes to you</small>
        </div>
      </div>
      <p className="m-0 flex gap-1.5 text-meta text-fg-dim">
        <Icon name="lock" size={12} className="mt-0.5" />
        It decides every call and logs every crossing. It cannot be talked to.
      </p>
    </div>
  );
}

function RosterGrid({ roster, held, cards }: { roster: Roster; held: number | null; cards: number | null }) {
  return (
    <div data-spec="agents.door" className="flex flex-col gap-3.5">
      <TheDoor roster={roster} cards={cards} />
      <div className="grid grid-cols-1 gap-3.5 @2xl:grid-cols-2">
        {roster.principals.filter((p) => p.name !== "sentinel").map((p) => (
          <AgentCard key={p.name} p={p} held={held} />
        ))}
      </div>
    </div>
  );
}

/** The roster, and two counts that are not the same thing. `held` is the runs read's own `waiting` state: which agent's run is stopped on a card, and what
 *  an agent's card says of it. `cards` is the number the whole product shows for what waits on the owner (the stream's `approvals`: the badge, the tab title,
 *  Today and the Approvals page), so the sentinel's "waiting" cannot say 2 while every other screen says 0. Both are read again on the existing event
 *  stream and never on a timer. */
export function useRoster() {
  const events = useRevision("events");
  const runsRev = useRevision("runs");
  const schedule = useRevision("schedule");
  const approvals = useRevision("approvals");
  const roster = useResource<Roster>(() => api<Roster>("/agents"),
    [events, runsRev, schedule, approvals]);
  const runs = useResource<RunsRead>(() => api<RunsRead>("/runs"), [runsRev, approvals]);
  const waiting = useStream().counts.approvals;
  return { roster, held: runs.data && !runs.error ? Number(runs.data.states?.waiting ?? 0) : null, cards: waiting === undefined ? null : Number(waiting) };
}

/** The analyst's card and its first five findings, drawn under the roster when the roster names the
 *  analyst. Its own component so the analyst is read only when there is a card to fill. */
function AnalystRow({ named }: { named: boolean }) {
  const analyst = useAnalyst(named);
  if (!named) return null;
  return (
    <div className="mt-5 grid grid-cols-1 items-start gap-3.5">
      <AnalystPanel analyst={analyst} />
      <FindingsCard analyst={analyst} limit={5} heading="Findings" />
    </div>
  );
}

function RosterPage({ roster, held, cards }: { roster: Resource<Roster>; held: number | null; cards: number | null }) {
  return (
    <>
      <div className="mb-4 flex flex-wrap items-end gap-4">
        <div>
          <h3 className="m-0 text-title text-fg">
            {roster.data ? headline(roster.data.count) : "Agents"}
          </h3>
          <p className="mt-1 mb-0 max-w-[68ch] text-meta text-fg-dim">
            Everyone that works for you, and what each may touch. None of them hold a key, and every call they make goes through the sentinel.
          </p>
        </div>
        <div className="ml-auto flex shrink-0 gap-2">
          <Button to="/activity"><Icon name="logs" size={14} />Every crossing</Button>
        </div>
      </div>
      <Loaded resource={roster} skeleton={6} read="the agents roster" isEmpty={(d) => !d.principals.length}
        empty={{ title: "No agents are named by this install's policy.",
                 hint: "A role appears here once the policy gives it a scope, a box or a job." }}>
        {(d) => <RosterGrid roster={d} held={held} cards={cards} />}
      </Loaded>
      <AnalystRow named={Boolean(roster.data?.principals.some((p) => p.name === "analyst"))} />
    </>
  );
}

/** The agents: the roster, or one agent's page when `name` is given. Advanced's Agents page draws it. */
export default function Agents({ name }: { name?: string }) {
  const { roster, held, cards } = useRoster();
  return (
    <section aria-label="Agents" className="@container min-w-0">
      {name ? <AgentDetail name={name} roster={roster} held={held} />
        : <RosterPage roster={roster} held={held} cards={cards} />}
    </section>
  );
}
