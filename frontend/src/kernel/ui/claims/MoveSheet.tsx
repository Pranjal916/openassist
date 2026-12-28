/* Move a claim into an area's note or a person's. Reached only from a lazy import: the dialog
 * library stays out of first paint. A name that has no note yet is fine; the move makes it. */
import { useState } from "react";

import type { Claim } from "../../../contract/wire";
import { Button, Seg } from "../kit";
import { Sheet } from "../Sheet";
import { Loaded } from "../State";

import { WHERE, useRoster, type Kind } from "./roster";

export default function MoveSheet({ claim, onPick, onClose }: {
  claim: Claim; onPick: (target: { area: string } | { person: string }) => Promise<void>;
  onClose: () => void;
}) {
  const [kind, setKind] = useState<Kind>("area");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const roster = useRoster(kind);
  const pick = (to: string) => { setBusy(true); return onPick(kind === "area" ? { area: to } : { person: to }); };

  return (
    <Sheet title="Move this fact" onClose={onClose}
      description={`“${claim.text}” is written into the note you pick and struck where it stands. Undo puts it back.`}>
      <div className="flex flex-col gap-3 p-4">
        <Seg label="move to" value={kind} onChange={(k) => { setKind(k); setName(""); }}
          options={[{ key: "area", label: "An area" }, { key: "person", label: "A person" }]} />
        <Loaded resource={roster} skeleton={2}
          empty={{ title: `No ${WHERE[kind]} yet.`, hint: "Name one below and the move makes its note." }}>
          {(entries) => (
            <div role="group" aria-label={`existing ${WHERE[kind]}`} className="flex flex-wrap gap-1.5">
              {entries.map((e) => (
                <Button key={e.name} size="xs" busy={busy} label={`Move to ${e.name}`}
                  onClick={() => pick(e.name)}>
                  {e.name} <span className="font-mono tnum text-fg-dimmer">{e.count}</span>
                </Button>
              ))}
            </div>
          )}
        </Loaded>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) pick(name.trim()); }}>
          <input value={name} onChange={(e) => setName(e.target.value)} aria-label={`a new ${kind}`}
            placeholder={kind === "area" ? "a new area, e.g. health" : "a new person, e.g. Alex"}
            className="min-w-0 flex-1 rounded border border-line bg-surface-2 px-3 py-1.5 text-meta
                       text-fg placeholder:text-fg-dimmer focus:border-brand focus:outline-none" />
          <Button type="submit" busy={busy} disabled={!name.trim()} title="name it first">Move</Button>
        </form>
      </div>
    </Sheet>
  );
}
