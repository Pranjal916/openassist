/* One agent's page, under Settings › Security: what it is, what it can reach, how its badge is derived and what it did.
 * `agents.reach` is the first card (`agents.critic` on the critic's page and `agents.sentinel`
 * on the sentinel's), `agents.badge` the second. Read-only like the roster: it shows policy
 * and never edits it, and nothing here is a switch.
 *
 * "Recently" is an existing read's own page: the schedule's occurrence history for a job's
 * principal and the scheduler, the runs read's newest page for the session. A principal with
 * no run source has none to list, and says so.
 */
import { api } from "../../../kernel/lib/api";
import { num } from "../../../kernel/lib/format";
import { useRevision } from "../../../kernel/lib/stream";
import { useResource } from "../../../kernel/lib/useResource";
import type { Resource } from "../../../kernel/lib/useResource";
import { Icon } from "../../../kernel/ui/Icon";
import { Button, Pill } from "../../../kernel/ui/kit";
import { Mark } from "../../../kernel/ui/Mark";
import { Empty } from "../../../kernel/ui/State";
import { AnalystPanel, FindingsCard, RunButton, useAnalyst } from "./Analyst";
import { Dash } from "./parts";
import type { Principal, Roster, RunsRead, ScheduleRead } from "./types";
import { costText, iconOf, reachLit, stamp, stateOf } from "./words";

type Recent = [number | null, string][];

async function loadRecent(p: Principal): Promise<Recent> {
  if (p.job || p.name === "scheduler") {
    const history = (await api<ScheduleRead>("/schedule")).history ?? [];
    return history.filter((h) => !p.job || h.job === p.job)
      .map((h) => [h.started_ts ?? h.scheduled_for ?? null,
                   [p.job ? null : h.job, h.status].filter(Boolean).join(" · ")]);
  }
  if (p.kind === "reviewer") {
    const said = p.last_run;
    return said?.what ? [[said.ts, `${said.status} on ${said.what}`]] : [];
  }
  if (p.kind === "turn") {
    const runs = (await api<RunsRead>("/runs")).items ?? [];
    return runs.filter((r) => !r.job)
      .map((r) => [r.started_ts ?? null, `${r.raw_prompt || r.task || "a turn"} · ${r.status ?? ""}`]);
  }
  return [];
}

/* The box's id under its kind: the console's principals run on the host, any other names the
   first word of where it runs. */
const boxId = (p: Principal): string =>
  p.runs_in.startsWith("the") ? "host" : (p.runs_in.split(" · ")[0] ?? p.runs_in);

/* Whether a principal has a run source to list at all, so an empty page and a missing source
   are not told as one sentence. */
const hasRecent = (p: Principal): boolean =>
  Boolean(p.job) || p.name === "scheduler" || p.kind === "turn" || p.kind === "reviewer";

const PORT = "absolute rounded-[0.1875rem] border-[0.09375rem]";
const portCls = (on: boolean) => on ? "border-solid border-fg bg-fg"
  : "border-dashed border-fg-dimmer bg-surface";

/* The box drawn with its three reaches: network on the left, its door on the right, files below.
   A lit port is a reach the policy names; an unlit one is a reach it does not. */
function BoxGlyph({ p }: { p: Principal }) {
  const { network, files, door } = p.reaches;
  return (
    <div className="my-3.5 mb-1 grid grid-cols-[1fr_6rem_1fr] grid-rows-[6rem_auto] items-center gap-x-3 gap-y-1">
      <div className="flex min-w-0 flex-col items-end gap-0.5 text-right">
        <span className="font-mono text-eyebrow uppercase text-fg-dimmer">Network</span>
        <code className="text-meta [overflow-wrap:anywhere]"><Dash value={network} /></code>
      </div>
      <div className="relative flex size-full flex-col items-center justify-center rounded-[1.25rem]
                      border-[0.09375rem] border-fg bg-surface-2">
        <i className={`${PORT} -left-1.5 top-1/2 h-[1.375rem] w-2.5 -translate-y-1/2 ${portCls(reachLit(network))}`} />
        <i className={`${PORT} -right-1.5 top-1/2 h-[1.375rem] w-2.5 -translate-y-1/2 ${portCls(reachLit(door))}`} />
        <i className={`${PORT} -bottom-1.5 left-1/2 h-2.5 w-[1.375rem] -translate-x-1/2 ${portCls(reachLit(files))}`} />
        <b className="text-ui font-bold">{p.box ?? "console"}</b>
        <small className="font-mono text-micro text-fg-dim">{boxId(p)}</small>
      </div>
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="font-mono text-eyebrow uppercase text-fg-dimmer">Door</span>
        <code className="text-meta [overflow-wrap:anywhere]"><Dash value={door} /></code>
      </div>
      <div className="col-start-2 flex flex-col items-center gap-0.5 text-center">
        <span className="font-mono text-eyebrow uppercase text-fg-dimmer">Files</span>
        <code className="text-meta"><Dash value={files} /></code>
      </div>
    </div>
  );
}

const SEC = "mt-[1.375rem] mb-2.5 flex items-center gap-1.5 font-mono text-eyebrow uppercase text-fg-dimmer";

function Derived({ p, tiers }: { p: Principal; tiers: Roster["tiers"] }) {
  const cell = "flex flex-col rounded-[0.5625rem] border border-line bg-surface-2 px-2.5 py-2";
  const small = "font-mono text-micro uppercase text-fg-dimmer";
  const plain = tiers[p.tier] ?? "";
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className={cell}><small className={small}>tier</small><b className="text-ui">{p.tier}</b></span>
      <span aria-hidden="true" className="text-fg-dim">+</span>
      <span className={cell}><small className={small}>taint now</small>
        <b className="text-ui"><Dash value={p.taint} /></b></span>
      <span aria-hidden="true" className="text-fg-dim">+</span>
      <span className={cell}><small className={small}>reaches</small>
        <b className="text-ui"><Dash value={p.reaches.network} /></b></span>
      <span className="px-0.5 font-mono text-lead">=</span>
      <span className="flex flex-col rounded-[0.5625rem] border border-fg bg-fg px-2.5 py-2 text-bg">
        <b className="text-ui">{p.taint ? `untrusted · ${plain}` : plain}</b></span>
    </div>
  );
}

function Detail({ p, roster, held }: { p: Principal; roster: Roster; held: number | null }) {
  const [mark, words] = stateOf(p, held);
  const rev = useRevision("events");
  const isAnalyst = p.name === "analyst";
  const analyst = useAnalyst(isAnalyst);
  const recent = useResource<Recent>(() => loadRecent(p), [p.name, rev]);
  const spec = p.name === "critic" ? "agents.critic"
    : p.name === "sentinel" ? "agents.sentinel" : "agents.reach";
  const kv = "m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-ui";
  const dt = "pt-[0.1875rem] font-mono text-eyebrow uppercase text-fg-dimmer";
  const rows = recent.data ?? [];
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-4">
        <span className="grid size-12 shrink-0 place-items-center rounded-[0.8125rem] border border-line bg-surface-2 text-fg">
          <Icon name={iconOf(p.name)} size={24} />
        </span>
        <div className="min-w-0">
          <h2 className="m-0 text-title text-fg">{p.title}</h2>
          <p className="mt-1.5 mb-0 max-w-[68ch] text-ui text-fg-dim">{p.role}</p>
        </div>
        <div className="ml-auto flex shrink-0 gap-2">
          {isAnalyst ? <RunButton analyst={analyst} label="Run now" /> : null}
          <Button to="/advanced/agents"><Icon name="back" size={14} />All agents</Button>
          <Button to="/activity"><Icon name="logs" size={14} />Its crossings</Button>
        </div>
      </div>
      <div className="mb-[1.125rem] grid grid-cols-1 gap-[1.125rem] lg:grid-cols-2">
        <section data-spec={spec} className="card card-pad min-w-0">
          <dl className={kv}>
            <dt className={dt}>Tier</dt>
            <dd className="m-0"><Pill>{p.tier}</Pill> {roster.tiers[p.tier] ?? ""}</dd>
            <dt className={dt}>State</dt>
            <dd className="m-0 inline-flex items-center gap-1.5"><Mark size={14} state={mark} /> {words}</dd>
            <dt className={dt}>Runs in</dt><dd className="m-0">{p.runs_in}</dd>
            <dt className={dt}>Scope</dt>
            <dd className="m-0"><code><Dash value={p.scope} /></code></dd>
            <dt className={dt}>Model lane</dt><dd className="m-0"><Dash value={p.lane} /></dd>
            <dt className={dt}>Route</dt>
            <dd className="m-0"><code><Dash value={p.route} /></code></dd>
            <dt className={dt}>May never</dt>
            <dd className="m-0 inline-flex items-center gap-1.5 text-fg-dim">
              <Icon name="lock" size={12} />{p.never}</dd>
          </dl>
          <h4 className={SEC}>What it can reach</h4>
          <BoxGlyph p={p} />
        </section>
        <section data-spec="agents.badge" className="card card-pad min-w-0">
          <h4 className={`${SEC} mt-0`}>The badge, derived</h4>
          <Derived p={p} tiers={roster.tiers} />
          <h4 className={SEC}>Today</h4>
          <div className="grid grid-cols-2 gap-4">
            <div className="min-w-0">
              <b className="num block font-mono text-num font-medium">
                {p.tokens_today ? num(p.tokens_today) : "—"}</b>
              <small className="text-meta text-fg-dimmer">tokens</small>
            </div>
            <div className="min-w-0">
              <b className="num block font-mono text-num font-medium">{costText(p)}</b>
              <small className="text-meta text-fg-dimmer">cost</small>
            </div>
          </div>
          <h4 className={SEC}>Recently</h4>
          {!recent.error && rows.length ? (
            <ul className="m-0 list-none p-0">
              {rows.map(([at, what], i) => (
                <li key={i} className="grid grid-cols-[auto_1.125rem_1fr] items-baseline gap-2.5 border-b border-line py-[0.5625rem] text-ui last:border-b-0">
                  <time className="num font-mono text-meta text-fg-dimmer">{stamp(at)}</time>
                  <Icon name="activity" size={14} className="self-center text-fg-dim" />
                  <b className="font-semibold">{what}</b>
                </li>
              ))}
            </ul>
          ) : recent.loading || recent.error || !hasRecent(p) ? (
            <p className="m-0 text-meta text-fg-dim">
              {recent.loading ? "Reading…"
                : recent.error ? "Could not read this one's history."
                : "This screen does not read a history for this one yet."}
            </p>
          ) : null}
          {p.verdicts && p.verdicts.concur + p.verdicts.challenge > 0 ? (
            <p className="m-0 mt-2 text-meta text-fg-dim">
              {p.verdicts.concur} concur · {p.verdicts.challenge} challenge, today
            </p>
          ) : null}
        </section>
      </div>
      {isAnalyst ? (
        <div className="flex flex-col gap-[1.125rem]">
          <AnalystPanel analyst={analyst} full />
          <FindingsCard analyst={analyst} heading="All findings" />
        </div>
      ) : null}
    </>
  );
}

export default function AgentDetail({ name, roster, held }: {
  name: string; roster: Resource<Roster>; held: number | null;
}) {
  const p = roster.data?.principals.find((x) => x.name === name);
  return (
    <div className="grow shrink-0">
      {roster.error ? (
        <p className="m-0 text-meta text-fg-dim">{roster.error}</p>
      ) : roster.data && !p ? (
        <Empty title="No such agent." hint="This install's policy does not name it."
          action={<Button to="/advanced/agents">All agents</Button>} />
      ) : p && roster.data ? <Detail p={p} roster={roster.data} held={held} /> : (
        <p className="m-0 text-meta text-fg-dim">{roster.error ?? "Reading…"}</p>
      )}
    </div>
  );
}
