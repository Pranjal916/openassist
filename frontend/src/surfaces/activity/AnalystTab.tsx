/* Activity's Analyst tab: a read-only agent reads last night's logs and ledger and files what looks wrong, and these are its findings, ONE FLAT LIST,
 * critical first, each with a dot for its tier. EVERY LINE IS `GET /analyst/findings`'s. The analyst reads and files and nothing here acts on a finding
 * (wall W5): the one control that asks for anything is Run now, which only asks the scheduler for a run, and a finding's own button is a link to a page
 * that exists (`findingActions`), never a call. A finding is its own sentence, what it suggests, and when it was filed and what became of the push a
 * critical earned. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { clock } from "../../kernel/ui/clock";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { Failed, Skeleton } from "../../kernel/ui/State";
import type { AnalystRead, Finding } from "./types";
import { actionOf } from "./findingActions";
import { ANALYST, groupsOf, pushWords } from "./words";

const DOT: Record<string, string> = { critical: "bg-stop", warning: "bg-signal-solid", note: "bg-fg-dimmer", model: "bg-fg-dimmer" };

function FindingRow({ finding, group, ranAt }: { finding: Finding; group: string; ranAt: number | null }) {
  const push = pushWords(finding.page);
  const action = actionOf(finding);
  const when = [ranAt ? clock(ranAt) : "", push].filter(Boolean).join(" · ");
  return (
    <li className="flex items-start gap-3 border-t border-line px-4 py-3.5 first:border-t-0" data-testid="finding" data-tier={finding.tier}>
      <span aria-label={ANALYST.sev(group)} role="img" className={`mt-2 size-2 shrink-0 rounded-full ${DOT[group] ?? DOT.note}`} />
      <div className="min-w-0 flex-1">
        <p className="m-0 text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={finding.what} /></p>
        {finding.suggested_action && finding.suggested_action !== "None." ? (
          <p className="m-0 mt-0.5 text-body text-fg-dim [overflow-wrap:anywhere]"><Shown text={finding.suggested_action} /></p>
        ) : null}
        {when ? <p className="m-0 mt-1 text-meta text-fg-dimmer tnum">{when}</p> : null}
      </div>
      {action ? <Button size="xs" to={action.to}>{action.label}</Button> : null}
    </li>
  );
}

export default function AnalystTab() {
  const events = useRevision("events");
  const schedule = useRevision("schedule");
  const read = useResource<AnalystRead>(() => api<AnalystRead>("/analyst/findings"), [events, schedule]);
  const [pressing, setPressing] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const data = answered(read);
  const running = pressing || data?.state === "running";
  const run = () => {
    setPressing(true);
    setSaid(null);
    api("/analyst/run", { method: "POST" })
      .then(read.reload)
      .catch((e: unknown) => setSaid(`${ANALYST.notStarted}: ${errorText(e)}`))
      .finally(() => setPressing(false));
  };
  const ranAt = data?.run ? data.run.finished_ms ?? data.run.started_ms : null;
  /* One list in the tiers' order: a finding keeps the dot of the group it is in, and no heading names a group. */
  const all = data ? groupsOf(data.findings).flatMap((g) => g.items.map((finding) => ({ finding, group: g.key }))) : [];
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <p className="m-0 min-w-[14rem] flex-1 text-ui text-fg-dim">{ANALYST.intro}</p>
        <Button onClick={run} busy={running} busyLabel={ANALYST.running}>
          <span className="inline-flex items-center gap-1.5"><Icon name="play" size={12} />{ANALYST.runNow}</span>
        </Button>
      </div>
      <Said text={said} bad />
      {read.data === null && read.error === null ? <Skeleton lines={3} shape="row" /> : null}
      {read.error ? <Failed error={read.error} retry={read.reload} read={ANALYST.read} /> : null}
      {data?.state === "failed" ? <p role="alert" className="m-0 text-body text-fg-dim">{ANALYST.failed(data.failure)}</p> : null}
      {data && data.state === "none" ? <p className="m-0 card px-4 py-6 text-center text-body text-fg-dim">{ANALYST.never}</p> : null}
      {data && data.state !== "none" && data.findings.length === 0 ? <p className="m-0 card px-4 py-6 text-center text-body text-fg-dim">{ANALYST.nothing}</p> : null}
      {all.length ? (
        <ul aria-label="findings" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
          {all.map(({ finding, group }) => <FindingRow key={finding.id} finding={finding} group={group} ranAt={ranAt} />)}
        </ul>
      ) : null}
    </div>
  );
}
