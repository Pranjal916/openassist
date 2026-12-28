/* Memory › Read: exactly what one turn was handed from memory, and how much of its budget that was. A picker lists the turns that were handed any,
 * newest first; the budget bar splits what rides with every turn (the head of MEMORY.md, the notes a pinned chat carries) from what this turn's
 * words matched; each item shows what it is and, for a match, how near it came to the turn's best. The turn rides the address (`?t=<run>`), so
 * the trace's "Open in Memory" and a refresh land on the same reading. The budget and the items are `kernel/ui/claims/HandedFromMemory`, which
 * the turn's own trace page draws too. */
import { useSearchParams } from "react-router-dom";

import type { MemoryTurn, MemoryTurnRead } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { when } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Button } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";

import { HandedFromMemory } from "../../kernel/ui/claims/HandedFromMemory";

const turnName = (t: Pick<MemoryTurn, "title" | "turn" | "at">) =>
  t.title ? `${t.title}${t.turn ? ` · turn ${t.turn}` : ""}` : `A turn · ${when(t.at)}`;

export default function ReadTab() {
  const [params, setParams] = useSearchParams();
  const revision = useRevision("memory");
  const turns = useResource<{ turns: MemoryTurn[] }>(() => api<{ turns: MemoryTurn[] }>("/memory/turns?limit=40"), [revision]);
  const list = turns.data?.turns ?? [];
  const asked = params.get("t") ?? params.get("run") ?? "";
  const run = asked || list[0]?.run || "";
  const read = useResource<MemoryTurnRead | null>(
    () => (run ? api<MemoryTurnRead>(`/memory/turns/${encodeURIComponent(run)}`) : Promise.resolve(null)), [run]);
  // A turn named in the address that the list does not hold (an older one) is still read, and named in the picker.
  const options = list.some((t) => t.run === run) || !read.data ? list
    : [{ run, at: read.data.at, title: read.data.title, turn: read.data.turn, session: read.data.session, items: read.data.items.length, tokens: read.data.used }, ...list];

  return (
    <div>
      <p className="m-0 mb-3 text-ui text-fg-dim">Exactly what one turn was handed from memory, and why.</p>
      <Loaded resource={turns} skeleton={3} skeletonShape="row" read="the turns" firstRun
        isEmpty={(d) => !d.turns.length && !asked}
        empty={{ title: "Nothing has been read yet.", hint: "Each turn that is handed memory leaves a row here." }}>
        {() => (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-3">
              <label className="min-w-0">
                <span className="sr-only">Turn</span>
                <select value={run} onChange={(e) => setParams((p) => { p.set("t", e.target.value); return p; }, { replace: true })}
                  className="h-10 max-w-full cursor-pointer rounded-sm border border-line-ctl bg-surface px-3 text-ui text-fg max-nav:h-11">
                  {options.map((t) => <option key={t.run} value={t.run}>{turnName(t)}</option>)}
                </select>
              </label>
              {run ? <Button ghost size="xs" to={`/chat/run/${encodeURIComponent(run)}`}>Open its trace</Button> : null}
            </div>
            <Loaded resource={read} skeleton={4} skeletonShape="row" read="this turn's memory"
              missing={{ title: "That turn is not in the log.", hint: "It may be older than the log keeps." }}
              isEmpty={(d) => d === null}>
              {(d) => d ? <HandedFromMemory read={d} /> : null}
            </Loaded>
          </>
        )}
      </Loaded>
    </div>
  );
}
