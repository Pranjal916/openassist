/* The memory tab: the area of memory this space names (`memory.area` in its manifest), whether the owner sealed it to chats of this space or left it open to every chat
 * (Open / Sealed, `PUT /spaces/{name}/layout {sealed}`; open is the default and a chat in the space ranks the area first, `core/memory/app/spacescope.py`), and the live claims
 * filed under it (`GET /memory/claims?view=area:<name>`), each a row the owner can pin, reword or forget, as on Memory's own page. */
import { useState } from "react";
import { Link } from "react-router-dom";

import type { ClaimPage, SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { ClaimRow } from "../../kernel/ui/claims/ClaimRow";
import { useClaimActs, type Told } from "../../kernel/ui/claims/ClaimActs";
import { Plate } from "../../kernel/ui/claims/parts";
import { SAID } from "../../kernel/ui/claims/words";
import { Said, errorText, notSaved } from "../../kernel/ui/feedback";
import { Seg } from "../../kernel/ui/Seg";
import { Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { MEMORY } from "./words";

export function MemoryTab({ row, reload }: { row: SpaceRow; reload: () => void }) {
  const { area, sealed } = row.memory;
  const revision = useRevision("memory");
  const [version, setVersion] = useState(0);
  const [told, setTold] = useState<Told | null>(null);
  const [saving, setSaving] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const claims = useResource<ClaimPage["claims"]>(
    () => api<ClaimPage>(`/memory/claims?view=${encodeURIComponent(`area:${area}`)}&limit=100`).then((page) => page.claims), [area, revision, version]);
  const { acts, sheets } = useClaimActs(setTold, () => setVersion((v) => v + 1));

  async function seal(next: "open" | "sealed") {
    setSaving(true); setSaid(null);
    try {
      await api<SpaceRow>(`/spaces/${encodeURIComponent(row.name)}/layout`, { method: "PUT", body: { sealed: next === "sealed" } });
      reload();
    } catch (error) { setSaid(notSaved(error)); }
    finally { setSaving(false); }
  }
  async function undo(trace: string) {
    try {
      await api(`/memory/changes/${encodeURIComponent(trace)}/revert`, { method: "POST" });
      setVersion((v) => v + 1);
      setTold({ text: SAID.undone });
    } catch (error) { setTold({ text: `That could not be undone. ${errorText(error)}`, bad: true }); }
  }
  return (
    <section aria-label={MEMORY.scope}>
      <div className="card mb-4 flex flex-wrap items-center gap-3 p-4">
        <div className="min-w-0 flex-1 basis-60">
          <div className="text-lead font-medium text-fg">{MEMORY.scope}</div>
          <div className="break-words text-body text-fg-dim">{MEMORY.area(area, sealed)}</div>
        </div>
        <Seg label={MEMORY.share} value={sealed ? "sealed" : "open"} busy={saving} onChange={(key) => void seal(key)}
          options={[{ key: "open", label: MEMORY.open, hint: MEMORY.openHint }, { key: "sealed", label: MEMORY.sealed, hint: MEMORY.sealedHint }]} />
      </div>
      {sealed ? null : <p className="m-0 mb-3 text-body text-fg-dim">{MEMORY.sealAdvice}</p>}
      <Said text={said} bad />
      <Loaded resource={claims} read="this area's facts" skeleton={3} skeletonShape="row" empty={{ title: MEMORY.none }} isEmpty={(rows) => rows.length === 0}>
        {(rows) => (
          <Plate label={MEMORY.list}>
            {rows.map((claim) => <ClaimRow key={claim.id} claim={claim} acts={acts} spaces={{ [row.name]: row.title }} />)}
          </Plate>
        )}
      </Loaded>
      <p className="m-0 mt-3 text-body"><Link to="/memory" className="text-brand no-underline hover:underline">{MEMORY.all}</Link></p>
      <p className="m-0 mt-2.5 text-body italic text-fg-dimmer">{MEMORY.note}</p>
      {sheets}
      {told && !told.bad ? (
        <Toast key={told.text + (told.trace ?? "")} message={told.text} onGone={() => setTold(null)} lasts={told.trace ? 8000 : undefined}
          action={told.trace ? { label: "Undo", run: () => { const trace = told.trace!; setTold(null); void undo(trace); } } : undefined} />
      ) : null}
      {told?.bad ? <Said text={told.text} bad /> : null}
    </section>
  );
}
