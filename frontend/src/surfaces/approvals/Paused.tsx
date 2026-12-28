/* Still paused: cards the owner DENIED whose run the process that runs turns could not carry on. The deny stands and the held call will never run, but the run waits for a second Deny
 * to close it, and a decided card is no row of the queue, so the badge counted it and this page drew nothing (`GET /approvals?state=paused`, the same cards the badge adds). Each is
 * answered by the same Deny the card took (`POST /approvals/{id}/decide`), which the console answers on such a card by trying the run once more and deciding nothing new. A page with none
 * draws nothing. */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import type { Approval, DecideResult } from "../../kernel/lib/approvaltypes";
import type { Named } from "../../kernel/lib/pluginName";
import type { Resource } from "../../kernel/lib/useResource";
import { errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { pluginName } from "../../kernel/lib/pluginName";
import { PAUSED } from "../../kernel/lib/stillpaused";
import { decidedTitle } from "./words";

function Row({ row, plugins, again }: { row: Approval; plugins: Named[]; again: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const turn = row.session_id ? `/chat/${encodeURIComponent(row.session_id)}` : null;
  const tap = () => {
    setBusy(true);
    setSaid(null);
    api<DecideResult>(`/approvals/${row.id}/decide`, { method: "POST", body: { decision: "deny" } })
      .then((out) => {
        if (out.resumed === false && out.status === "failed") setSaid(out.output || PAUSED.stillStuck);
        else again();
      })
      .catch((e: unknown) => setSaid(PAUSED.notCarried(errorText(e))))
      .finally(() => setBusy(false));
  };
  return (
    <li data-testid="paused-row" data-approval={row.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
      <PluginAvatar name={row.plugin ? pluginName(row.plugin, plugins) : null} />
      <div className="min-w-0 flex-1 basis-56">
        <p className="m-0 text-ui font-medium text-fg [overflow-wrap:anywhere]"><Shown text={decidedTitle(row, plugins)} /></p>
        <p className="m-0 text-body text-fg-dim">{PAUSED.line}</p>
        {said ? <p role="alert" className="m-0 mt-1 text-meta text-fg-dim"><Shown text={said} /></p> : null}
      </div>
      {turn ? <Link to={turn} className="text-body font-medium text-brand no-underline hover:underline">{PAUSED.open}</Link> : null}
      <Button size="xs" busy={busy} busyLabel={PAUSED.trying} onClick={tap}>{PAUSED.deny}</Button>
    </li>
  );
}

export function Paused({ paused, plugins }: { paused: Resource<Approval[]>; plugins: Named[] }) {
  const list = Array.isArray(paused.data) ? paused.data : [];
  if (!list.length) return null;
  return (
    <section aria-labelledby="still-paused" className="flex flex-col gap-2.5">
      <h2 id="still-paused" className="m-0 flex items-center gap-2 text-title font-semibold text-fg">{PAUSED.title}</h2>
      <ul aria-label="still paused" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
        {list.map((row) => <Row key={row.id} row={row} plugins={plugins} again={paused.reload} />)}
      </ul>
    </section>
  );
}
