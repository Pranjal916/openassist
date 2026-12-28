/* Memory › Stored › who reads each area. Sealing is per area: an area no space owns (health, home, money) is sealed here, and a space's own area by the same switch (the server
 * writes the space's layout for it, so this and the space's Memory tab agree). `PUT /memory/areas/{name} {sealed}`; `core/memory/app/spacescope.py` is the rule. A failed
 * save says so and leaves the switch where the server has it. The rows are the areas that hold a fact, and a sealed one that holds none, so it can be opened.
 * A sealed area that holds none and that no space owns is what a removed space leaves (`SqliteSpaces.remove` keeps its seal): it is shown with a way to drop it, which is the same
 * `PUT {sealed: false}` and says first what it opens. Memory draws this card even when no area holds a fact, for that area's sake (`alone`). */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { Button } from "../../kernel/ui/kit";
import { errorText } from "../../kernel/ui/feedback";
import { Seg } from "../../kernel/ui/Seg";
import { useRoster } from "../../kernel/ui/claims/roster";

import { useMemory } from "./context";
import { SEALS } from "./words";

export function AreaSeals({ spaces, alone }: { spaces: Record<string, string>; alone?: string }) {
  const { say } = useMemory();
  const areas = useRoster("area");
  const [busy, setBusy] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const rows = (areas.data ?? []).filter((row) => typeof row.sealed === "boolean");
  /* Alone, under no tier of facts, only what a removed space left is worth a card of its own. */
  const shown = alone ? rows.filter(left) : rows;
  if (!shown.length) return null;

  async function seal(name: string, sealed: boolean, dropped = false) {
    setBusy(name);
    try {
      await api(`/memory/areas/${encodeURIComponent(name)}`, { method: "PUT", body: { sealed } });
      areas.reload();
      say({ text: dropped ? SEALS.dropped(name) : SEALS.said(name, sealed) });
    } catch (error) { say({ text: SEALS.failed(errorText(error)), bad: true }); }
    finally { setBusy(null); setAsking(null); }
  }
  const card = (
    <div className="card mb-3 p-4" role="group" aria-label={SEALS.title}>
      <p className="m-0 mb-3 text-body text-fg-dim">{SEALS.advice}</p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {shown.map((row) => (
          <li key={row.name} className="flex flex-wrap items-center gap-3">
            <span className="min-w-0 flex-1 basis-40 break-words text-lead text-fg">
              {/* An area a space owns is called by the space's title, as everywhere else: the slug is the area's address, not its name. */}
              {row.space ? spaces[row.space] ?? row.name : row.name}<span className="ml-2 text-body text-fg-dimmer tnum">{row.count}</span>
              {left(row) ? <span className="mt-0.5 block text-meta text-fg-dimmer">{SEALS.left}</span> : null}
            </span>
            {left(row) ? (
              asking === row.name ? (
                <span className="flex flex-wrap items-center gap-2">
                  <span className="text-ui text-fg-dim">{SEALS.dropAsk}</span>
                  <Button tone="stop" disabled={busy === row.name} onClick={() => void seal(row.name, false, true)}>{SEALS.dropIt}</Button>
                  <Button ghost onClick={() => setAsking(null)}>{SEALS.keep}</Button>
                </span>
              ) : <Button line onClick={() => setAsking(row.name)}>{SEALS.drop}</Button>
            ) : null}
            <Seg label={SEALS.group(row.name)} value={row.sealed ? "sealed" : "open"} busy={busy === row.name} small
              onChange={(key) => void seal(row.name, key === "sealed")}
              options={[{ key: "open", label: SEALS.open, hint: SEALS.openHint },
                { key: "sealed", label: SEALS.sealed, hint: SEALS.sealedHint(row.space, row.space ? spaces[row.space] : null) }]} />
          </li>
        ))}
      </ul>
    </div>
  );
  return alone ? <section aria-label={alone} className="mt-6 first:mt-0"><h2 className="m-0 mb-3 text-title font-semibold text-fg">{alone}</h2>{card}</section> : card;
}

/** A sealed area that holds no fact and that no installed space owns: what a removed space leaves. */
const left = (row: { sealed?: boolean; count: number; space?: string | null }) => row.sealed === true && row.count === 0 && !row.space;
