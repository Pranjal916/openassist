/* What one turn was handed from memory, against its budget: the bar that splits what rides with every turn from what its words matched, then each
 * item with what it is and, for a match, how near it came to the turn's best. `GET /memory/turns/{run}` is its one source (`MemoryTurnRead`).
 *
 * SHARED BY TWO PAGES THAT SHOW THE SAME FACT: Memory › Read, where any turn is picked, and a turn's own trace, where it is the one that
 * turn was handed. Only an item of doubtful origin carries a label: the log records one for those and measures nothing for the rest, so an
 * item with none is unmeasured, never "own". */
import type { MemoryTurnRead } from "../../../contract/wire";

import { Icon } from "../Icon";

import { LabelTag, Plate, PlateRow, Quiet } from "./parts";

const KIND = { note: "note excerpt", pinned: "pinned", claim: "claim" } as const;

/** A match as the share of the turn's best, without its leading zero: ".82". */
const share = (match: number) => (match >= 1 ? "1.0" : match.toFixed(2).replace(/^0/, ""));

function Budget({ read }: { read: MemoryTurnRead }) {
  const cap = Math.max(read.cap, read.used, 1);
  const pct = (n: number) => `${Math.min(100, (n / cap) * 100)}%`;
  return (
    <section aria-label="budget" className="mb-4 rounded-l bg-surface p-4 shadow-rest">
      <p className="m-0 mb-2.5 flex flex-wrap items-baseline gap-x-3 text-ui">
        <b className="font-semibold tnum text-fg">{read.items.length} {read.items.length === 1 ? "item" : "items"} · {read.used.toLocaleString()} of {read.cap.toLocaleString()} tokens</b>
        <span className="text-meta text-fg-dimmer">memory budget for one turn</span>
      </p>
      <div role="img" aria-label={`${read.used} of ${read.cap} tokens used`} className="flex h-2.5 gap-0.5 overflow-hidden rounded-pill bg-surface-3">
        <b className="block h-full bg-fg-dimmer" style={{ width: pct(read.always) }} />
        <b className="block h-full bg-brand" style={{ width: pct(read.matched) }} />
      </div>
      <p className="m-0 mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-meta text-fg-dimmer">
        <span className="inline-flex items-center gap-1.5"><i aria-hidden="true" className="inline-block size-2 rounded-pill bg-fg-dimmer" />Always handed · {read.always.toLocaleString()}</span>
        <span className="inline-flex items-center gap-1.5"><i aria-hidden="true" className="inline-block size-2 rounded-pill bg-brand" />Retrieved by match · {read.matched.toLocaleString()}</span>
        <span className="inline-flex items-center gap-1.5"><i aria-hidden="true" className="inline-block size-2 rounded-pill bg-surface-3" />Unused budget · {Math.max(0, read.cap - read.used).toLocaleString()}</span>
      </p>
    </section>
  );
}

/** What the session had read when the turn began, in a sentence: an item handed to a session that had read outside content is outside content too. */
const postureLine = (p: MemoryTurnRead["posture"]) => {
  const read = [p.internet && "from the web", p.memory && "from outside notes"].filter(Boolean);
  return read.length ? `This chat had already read content ${read.join(" and ")} when the turn began.`
    : "This chat had read nothing untrusted when the turn began.";
};

function Items({ read }: { read: MemoryTurnRead }) {
  if (!read.items.length) return <Quiet title="This turn was handed nothing from memory." />;
  return (
    <>
      <Plate label="what the turn was handed">
        {read.items.map((item, i) => (
          <PlateRow key={`${item.path}:${i}`}>
            <span aria-hidden="true" className="grid size-7 shrink-0 place-items-center rounded-sm bg-surface-2 text-fg-dim">
              <Icon name={item.kind === "pinned" ? "pin" : item.kind === "note" ? "doc" : "memory"} size={14} />
            </span>
            <div className="min-w-0 flex-1">
              <p className="m-0 break-words text-ui font-medium text-fg">
                {item.text || (item.path === "MEMORY.md" ? "The top of MEMORY.md, what it knows about you" : item.path)}
              </p>
              <p className="m-0 mt-0.5 flex flex-wrap items-center gap-x-2 text-meta text-fg-dimmer">
                <LabelTag label={item.label} /><span>{KIND[item.kind]}</span>
                {item.text ? <span className="font-mono">{item.path}</span> : null}
              </p>
            </div>
            <span className="shrink-0 font-mono text-meta tnum text-fg-dimmer">
              {item.match !== null ? share(item.match) : item.kind === "claim" ? "newest" : "always"}
            </span>
          </PlateRow>
        ))}
      </Plate>
      <p className="mt-3 text-body text-fg-dimmer">{postureLine(read.posture)}</p>
      {read.items.some((i) => i.label) ? (
        <p className="mt-3 text-body italic text-fg-dimmer">
          Outside items were marked as outside when they were handed over, so the model treats them as someone else's words.
        </p>
      ) : null}
    </>
  );
}

/** The budget and the items of one turn's read. */
export function HandedFromMemory({ read }: { read: MemoryTurnRead }) {
  return <><Budget read={read} /><Items read={read} /></>;
}
