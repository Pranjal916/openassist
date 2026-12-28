/* The Vault's access log: the chain bar (verify state, row count, anchor, Verify now) and the rows under it, newest first, every read and write.
 * Both are `GET /api/v1/vault/audit`: a row holds an actor, an action, a path and a reason, never a value, and a chain that does not hold says so
 * in the bar and on the rows it can no longer vouch for. The log's own credential select narrows it to one credential (`filter`). */
import { useEffect, useState } from "react";

import { num, when } from "../../kernel/lib/format";
import { visible } from "../../kernel/lib/visible";
import type { Resource } from "../../kernel/lib/useResource";
import { clock24 } from "../../kernel/ui/clock";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { Button, Fold } from "../../kernel/ui/kit";
import type { SecretRow } from "./rows";
import { Empty, Failed, Skeleton } from "../../kernel/ui/State";

export type AuditRow = {
  at_ms: number | null; actor: string; action: string; path: string; kind: string;
  why: string; outcome: string; linked: boolean;
};

export type Chain = {
  state: "verified" | "broken"; rows: number; break_at: number | null;
  anchor: "anchored" | "unanchored" | "broken" | "unreadable"; findings: string[]; checked_ms: number;
};

export type AuditRead = { name: string | null; rows: AuditRow[]; chain: Chain };

const LINKS = Array.from({ length: 9 }, (_, i) => i);
const PLATE = "rounded-card bg-surface shadow-rest";

/** What the bar says about the chain, in the words the page uses while it holds and plain ones when it does not. */
export function chainWords(read: AuditRead): { head: string; sub: string; ok: boolean } {
  const { chain } = read;
  const anchor = chain.anchor === "anchored" ? "anchored" : "not anchored";
  if (chain.state === "broken") {
    const where = chain.break_at !== null ? `Access log broken at row ${num(chain.break_at)}` : "Access log broken";
    return { head: where, sub: `${num(chain.rows)} rows · tamper-evident · ${chain.findings[0] ?? anchor}`, ok: false };
  }
  const last = read.rows[0];
  return {
    head: `${num(chain.rows)} key events, record intact`,
    sub: `Every add, use, replace and forget is tamper-evident · ${anchor} · verified ${clock24(chain.checked_ms)}${last?.at_ms ? ` · last: ${visible(last.path)} ${visible(last.action)} ${clock24(last.at_ms)}` : ""}`,
    ok: true,
  };
}

function ChainBar({ read, busy, onVerify }: { read: AuditRead; busy: boolean; onVerify: () => void }) {
  const { head, sub, ok } = chainWords(read);
  return (
    <div data-spec="vault.audit" data-chain={ok ? "verified" : "broken"} className={`${PLATE} flex flex-wrap items-center gap-3.5 px-4 py-3`}>
      <Icon name={ok ? "approvals" : "alert"} size={20} className={ok ? "" : "text-stop"} />
      <div className="min-w-0 grow">
        <b className="block text-ui font-semibold text-fg">{head}</b>
        <small className="tnum text-meta text-fg-dim">{sub}</small>
      </div>
      <span className="flex items-center" aria-hidden="true">
        {LINKS.map((i) => (
          <i key={i} className={`mr-[-0.1875rem] block h-2.5 w-3.5 rounded-[0.25rem] border-[0.09375rem]
            ${i === 8 ? (ok ? "border-fg bg-fg" : "border-stop bg-stop") : "border-fg-dim bg-surface"}`} />
        ))}
      </span>
      <Button size="xs" ghost busy={busy} onClick={onVerify}><Icon name="refresh" size={12} />Verify now</Button>
    </div>
  );
}

export function AccessLog({ audit, filter, credentials, chosen, onFilter, onSaid }: {
  audit: Resource<AuditRead>; filter: string | null; credentials: SecretRow[]; chosen: string; onFilter: (row: SecretRow | null) => void; onSaid: (text: string) => void;
}) {
  /* The `checked_ms` of the read Verify now was pressed over; its answer is the first read that differs. */
  const [verifying, setVerifying] = useState<number | null>(null);
  const [opened, setOpened] = useState(false);
  useEffect(() => {
    if (verifying === null || audit.loading) return;
    if (audit.error) {
      setVerifying(null);
      onSaid(`The record could not be read: ${audit.error}`);
    } else if (audit.data && audit.data.chain.checked_ms !== verifying) {
      setVerifying(null);
      const { chain } = audit.data;
      onSaid(chain.state === "verified" ? `Chain verified just now: ${chain.rows.toLocaleString()} rows, no break.` : `${chainWords(audit.data).head}.`);
    }
  }, [verifying, audit.loading, audit.error, audit.data, onSaid]);

  const read = audit.data;
  return (
    <section aria-labelledby="audit-chain" className="flex flex-col gap-2.5">
      <h2 id="audit-chain" className="m-0 text-title font-semibold text-fg">Record</h2>
      {audit.error ? <Failed error={audit.error} retry={audit.reload} read="the access log" /> : !read ? <Skeleton lines={3} shape="row" says="Checking the record…" /> : (<>
        <ChainBar read={read} busy={verifying !== null} onVerify={() => { setVerifying(read.chain.checked_ms); audit.reload(); }} />
        {/* The rows are one tap away: the chain above is what most visits need, and the credential select narrows them to one. */}
        <Fold label={`Access log · newest first, every read and write${filter ? ` · only ${visible(filter)}` : ""}`} open={opened || filter !== null} onOpenChange={setOpened}
          labelClassName="text-ui font-semibold text-fg hover:underline">
        {/* THE CREDENTIAL FILTER LIVES IN THE LOG, not on every row of the list above: a row carries the prototype's Replace and Forget and nothing else. */}
        {credentials.length ? (
          <div className="mt-2">
            <label className="sr-only" htmlFor="vault-audit-credential">Credential</label>
            <select id="vault-audit-credential" className="input min-h-11 sm:min-h-0" value={chosen}
              onChange={(e) => onFilter(credentials.find((r) => r.key === e.target.value) ?? null)}>
              <option value="">All credentials</option>
              {credentials.map((r) => <option key={r.key} value={r.key}>{visible(r.secret)}</option>)}
            </select>
          </div>
        ) : null}
        <div data-spec="vault.audit" className={`${PLATE} min-w-0 overflow-hidden`}>
          {read.rows.length === 0 ? (
            <Empty kind={filter ? "filtered" : "empty"}
              title={filter ? `Nothing has used ${visible(filter)} yet.` : "The access log is empty."}
              hint={filter ? "Its first read or write will appear here." : "Every read and write of a credential lands here."} />
          ) : (
            <div className="scroll-x">
              <table className="tbl">
                <thead>
                  <tr><th>When</th><th>Actor</th><th>Action</th><th>Path</th><th>Why</th><th>Chain</th></tr>
                </thead>
                <tbody>
                  {read.rows.map((r, i) => (
                    <tr key={`${r.at_ms}-${i}`}>
                      <td className="m">{r.at_ms ? when(r.at_ms) : "—"}</td>
                      <td><code><Shown text={r.actor} /></code></td>
                      <td><Shown text={r.action} /></td>
                      <td className="m"><Shown text={r.path} /></td>
                      <td className="text-fg-dim"><Shown text={r.why} /></td>
                      <td title={r.linked ? undefined : "The chain no longer vouches for this row."}>
                        <Icon name={r.linked ? "check" : "close"} size={12} className={r.linked ? "" : "text-stop"} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        </Fold>
      </>)}
    </section>
  );
}
