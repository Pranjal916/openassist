/* Plans waiting for your yes: a plan-mode turn stops before anything runs and files no card, so it was in no list of what waits on the owner (`GET /waiting/plans`, the plans
 * the badge and Today count). Each row opens its conversation, where the plan card has Accept, Change and Reject, and carries Reject itself, so a plan whose card can no longer be drawn
 * is still answered from here. A page with none draws nothing. */
import { useState } from "react";
import { Link } from "react-router-dom";

import { PLAN_REJECTED, type HeldPlan } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import type { Resource } from "../../kernel/lib/useResource";
import { errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { PLANS } from "./words";

function Row({ plan, again }: { plan: HeldPlan; again: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const turn = plan.session_id ? `/chat/${encodeURIComponent(plan.session_id)}` : `/chat/run/${encodeURIComponent(plan.trace_id)}`;
  const reject = () => {
    setBusy(true);
    setSaid(null);
    api(`/runs/${encodeURIComponent(plan.trace_id)}/cancel`, { method: "POST", body: { reason: PLAN_REJECTED.reason } })
      .then(again)
      .catch((e: unknown) => setSaid(PLANS.notRejected(errorText(e))))
      .finally(() => setBusy(false));
  };
  return (
    <li data-testid="plan-row" data-run={plan.trace_id} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-0 flex-1 basis-56">
        <p className="m-0 text-ui font-medium text-fg [overflow-wrap:anywhere]"><Shown text={plan.title} /></p>
        <p className="m-0 text-body text-fg-dim">{plan.card ? PLANS.line : PLANS.gone}</p>
        {said ? <p role="alert" className="m-0 mt-1 text-meta text-fg-dim"><Shown text={said} /></p> : null}
      </div>
      <Link to={turn} className="text-body font-medium text-brand no-underline hover:underline">{plan.card ? PLANS.open : PLANS.openGone}</Link>
      <Button size="xs" busy={busy} busyLabel={PLANS.rejecting} onClick={reject}>{PLANS.reject}</Button>
    </li>
  );
}

export function Plans({ plans }: { plans: Resource<HeldPlan[]> }) {
  const list = Array.isArray(plans.data) ? plans.data : [];
  if (!list.length) return null;
  return (
    <section aria-labelledby="plans-waiting" className="flex flex-col gap-2.5">
      <h2 id="plans-waiting" className="m-0 flex items-center gap-2 text-title font-semibold text-fg">{PLANS.title}</h2>
      <ul aria-label="plans waiting" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
        {list.map((plan) => <Row key={plan.trace_id} plan={plan} again={plans.reload} />)}
      </ul>
    </section>
  );
}
