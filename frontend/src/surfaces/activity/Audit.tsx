/* Activity's Audit tab: the gateway's record told as sentences, with the hash chain's verdict on top and a file to take away. The chain
 * card is the scheduled check's own answer (`GET /health`'s `verify_chain`), never a claim made here: a check that has not run says so, a
 * break names where, and the card is red only for a break. The rows are the same calls the Log lists, every one of them (the product's own
 * reads included), each as who did it, what, and what decided it; the filters narrow them and Export CSV downloads what the server filters. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import type { Approval, HistoryPage } from "../../kernel/lib/approvaltypes";
import { pluginName } from "../../kernel/lib/pluginName";
import { ago, whenExact } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Failed, Loaded } from "../../kernel/ui/State";
import type { Plugin } from "../plugins/types";
import { deriveCalls, stamp, type Audit as AuditRead, type Run, type Runs } from "./callRows";
import { AUDIT, sentenceOf, whoOf, tagOf } from "./words";

type Health = { verify_chain: { checked_ms: number; breaks: string[]; alert: string } | null };
const READ = 500;

function Chain() {
  const health = useResource<Health>(() => api<Health>("/health"), []);
  const chain = answered(health)?.verify_chain;
  if (health.error) return <Failed error={health.error} retry={health.reload} read={AUDIT.chainRead} />;
  if (health.data === null) return null;
  const broken = chain && chain.breaks.length > 0;
  return (
    <section className="card card-pad flex flex-wrap items-center gap-4" aria-label="the audit chain" data-testid="chain">
      <div className="min-w-[12rem] flex-1">
        <b className={`inline-flex items-center gap-1.5 text-ui ${broken ? "text-stop" : "text-fg"}`}>
          <Icon name={broken ? "alert" : "check"} size={14} />
          {chain === null || chain === undefined ? AUDIT.chainNever : broken ? AUDIT.chainBroken(chain.breaks.length) : AUDIT.chainOk}
        </b>
        <p className="m-0 mt-0.5 text-body text-fg-dim">
          {chain ? AUDIT.checked(whenExact(chain.checked_ms), ago(chain.checked_ms)) : AUDIT.neverChecked}
          {broken ? <> · {AUDIT.breaks} <span className="font-mono"><Shown text={chain.breaks.slice(0, 3).join(", ")} /></span></> : null}
        </p>
      </div>
    </section>
  );
}

export default function Audit() {
  const events = useRevision("events");
  const approvalsRev = useRevision("approvals");
  const runsRev = useRevision("runs");
  const [plugin, setPlugin] = useState("");
  const [verdict, setVerdict] = useState("all");
  const [who, setWho] = useState("all");
  const plugins = useResource<Plugin[]>(() => api<Plugin[]>("/plugins"), [approvalsRev]);
  const waiting = useResource<Approval[]>(() => api<Approval[]>("/approvals"), [approvalsRev]);
  const decided = useResource<HistoryPage>(() => api<HistoryPage>("/approvals?state=history&limit=100"), [approvalsRev]);
  const runs = useResource<Runs>(() => api<Runs>("/runs?limit=500"), [runsRev]);
  const audit = useResource<AuditRead>(
    () => api<AuditRead>(`/audit?limit=${READ}${plugin ? `&plugin=${encodeURIComponent(plugin)}` : ""}`), [plugin, events, approvalsRev]);
  const named = answered(plugins) ?? [];
  const calls = audit.data
    ? deriveCalls({ lines: audit.data.lines ?? [], cards: [...(answered(waiting) ?? []), ...(answered(decided)?.items ?? [])],
        runs: (answered(runs)?.items ?? []) as Run[], show: "all" }) : [];
  const rows = calls.filter((c) => (verdict === "all" || tagOf(c).words === verdict) && (who === "all" || whoOf(c) === who));
  const exporting = verdict === "Refused" ? "&decision=deny" : verdict === "Allowed" ? "&decision=allow" : "";
  const href = `/api/v1/audit/export.csv?${plugin ? `plugin=${encodeURIComponent(plugin)}` : ""}${exporting}`.replace("?&", "?").replace(/\?$/, "");
  const select = (label: string, id: string, value: string, set: (v: string) => void, options: readonly (readonly [string, string])[]) => (
    <>
      <label className="sr-only" htmlFor={id}>{label}</label>
      <select id={id} className="input min-h-11 sm:min-h-0" value={value} onChange={(e) => set(e.target.value)}>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </>
  );
  return (
    <div className="flex flex-col gap-4">
      <Chain />
      <div className="flex flex-wrap items-center gap-3">
        {select(AUDIT.plugin, "audit-plugin", plugin, setPlugin,
          [["", AUDIT.allPlugins], ...named.map((p) => [p.name, pluginName(p.name, named)] as const)])}
        {select(AUDIT.verdict, "audit-verdict", verdict, setVerdict, AUDIT.verdicts)}
        {select(AUDIT.who, "audit-who", who, setWho, AUDIT.whos)}
        <a href={href} download title={AUDIT.exportHint} className="ml-auto no-underline">
          <Button size="xs">{AUDIT.export}</Button>
        </a>
      </div>
      <Loaded resource={audit} read="the audit" skeleton={8} skeletonShape="row" isEmpty={() => !rows.length}
        empty={{ title: calls.length ? AUDIT.nothing : AUDIT.none }}>
        {() => (
          <ul aria-label="audit" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
            {rows.map((c) => {
              const s = sentenceOf(c);
              return (
                <li key={c.key} data-testid="audit-row" className="flex items-start gap-3.5 border-t border-line px-4 py-3 first:border-t-0">
                  <span className="w-16 shrink-0 text-body tnum text-fg-dimmer" title={whenExact(c.at)}>{stamp(c.at)}</span>
                  <p className="m-0 min-w-0 text-ui leading-relaxed text-fg [overflow-wrap:anywhere]">
                    {s.by} {s.verb} <span className="font-mono"><Shown text={c.tool} /></span>
                    {c.plugin ? <span className="text-fg-dimmer"> ({<Shown text={pluginName(c.plugin, named)} />})</span> : null}. {s.verdict}
                  </p>
                </li>
              );
            })}
          </ul>
        )}
      </Loaded>
      {audit.data?.truncated || (audit.data?.total ?? 0) > READ ? <p className="m-0 text-meta text-fg-dimmer">{AUDIT.newest(READ, audit.data?.total ?? READ)}</p> : null}
    </div>
  );
}
