/* THE MAP ON A PHONE: the same model as the map, stacked to the width of the screen, since five columns drawn at their own scale do not fit one and a box that scrolls sideways hides its right half
 * without a word. The runs, then each room with the host it can reach, then Keys, and the two walls as the buttons that open them. Everything here is a button that opens the same panel its place on the map does. */
import { visible } from "../../../kernel/lib/visible";
import { same, type Sel } from "../sel";
import { MAP, ROOM_STATE_WORD, markLabel, runName, spanTitle } from "../words";
import type { MapModel } from "./build";
import { statusOf } from "./Runs";

type Props = { model: MapModel; sel: Sel | null; select: (s: Sel) => void; toggleRooms: () => void };

const HEAD = "mb-1.5 mt-3 font-mono text-[9.5px] tracking-[0.1em] text-fg-dimmer first:mt-0";
const DOT = { allowed: "bg-here", approved: "bg-here", held: "bg-signal-solid", denied: "bg-stop", "sent-back": "bg-fg-dimmer" } as const;
const ROW = "flex min-w-0 cursor-pointer items-center gap-2 rounded-m border bg-surface px-3 py-2 text-left text-meta text-fg";

export default function Stack({ model, sel, select, toggleRooms }: Props) {
  const line = (target: Sel, held = false): string => `${ROW} ${held ? "border-signal-solid" : same(sel, target) ? "border-brand" : "border-line"}`;
  const dim = model.quiet ? "opacity-70" : "";
  return (
    <div data-testid="map" data-stacked data-quiet={model.quiet} className="flex flex-col gap-1.5 p-3">
      <h3 className={`m-0 ${HEAD}`}>{MAP.runs}</h3>
      {model.runs.length === 0 ? <p className="m-0 text-meta font-medium text-fg-dimmer">{MAP.noRuns}</p> : null}
      {model.runs.map(({ view: v, top }) => {
        const target: Sel = { k: "run", trace: v.run.trace_id };
        const name = runName(v.run);
        return (
          <button key={v.run.trace_id} type="button" aria-label={`${top ? "" : "Reader "}${name}, ${statusOf(v)}`} aria-expanded={same(sel, target)} onClick={() => select(target)} className={`${line(target, v.phase === "waiting")} ${top ? "" : "ml-5"} ${v.phase === "done" ? "opacity-70" : ""}`}>
            <i className="size-2 flex-none rounded-full" style={{ background: `var(--c${v.colour})` }} />
            <span className="min-w-0 flex-1 truncate font-semibold">{visible(name)}</span>
            <span className={`flex-none font-mono text-[10px] ${v.phase === "waiting" ? "text-signal" : "text-fg-dimmer"}`}>{statusOf(v)}</span>
          </button>
        );
      })}
      {model.moreRuns ? <p className="m-0 font-mono text-[10px] text-fg-dim">{MAP.moreRuns(model.moreRuns.n)}</p> : null}

      <h3 className={HEAD}>{MAP.rooms}</h3>
      {model.rows.map((row) => {
        const target: Sel = { k: "room", room: row.room.key };
        const host: Sel = { k: "host", room: row.room.key };
        return (
          <div key={row.room.key} className={`flex flex-col gap-1 ${dim}`}>
            <button type="button" aria-label={`${row.room.name}, ${ROOM_STATE_WORD[row.state]}${row.held ? ", waiting on you" : ""}`} aria-expanded={same(sel, target)} onClick={() => select(target)} className={line(target, row.held)}>
              <span className="min-w-0 flex-1 truncate font-semibold">{visible(row.room.name)}</span>
              <span className={`flex-none font-mono text-[10px] ${row.state === "busy" ? "text-brand" : "text-fg-dimmer"}`}>{ROOM_STATE_WORD[row.state]}</span>
            </button>
            {row.sentinel.length ? (
              <div className="ml-5 flex flex-wrap gap-1">
                {row.sentinel.map((m) => {
                  const mark: Sel = { k: "span", key: m.key };
                  return (
                    <button key={m.key} type="button" aria-label={markLabel(m)} aria-expanded={same(sel, mark)} onClick={() => select(mark)}
                      className={`inline-flex h-7 min-w-0 max-w-full cursor-pointer items-center gap-1.5 rounded-pill border bg-surface px-2.5 text-[10px] text-fg-dim ${same(sel, mark) ? "border-brand" : "border-line"}`}>
                      <i className={`size-1.5 flex-none rounded-full ${DOT[m.kind]}`} /><span className="truncate">{visible(spanTitle(m.span))}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
            {row.host ? (
              <button type="button" aria-label={`${row.host.text}, ${row.host.tag}`} aria-expanded={same(sel, host)} onClick={() => select(host)} className={`${line(host)} ml-5 py-1.5 font-mono text-[10.5px]`}>
                <span className="min-w-0 flex-1 truncate">{visible(row.host.text)}{row.host.bytes ? ` · ${row.host.bytes}` : ""}</span>
                <span className={`flex-none text-[9px] ${row.host.lan ? "text-signal" : "text-fg-dimmer"}`}>{row.host.tag}</span>
              </button>
            ) : null}
          </div>
        );
      })}
      {model.fold ? <button type="button" onClick={toggleRooms} aria-expanded={model.fold.open} className={`${ROW} border-line bg-surface-2 font-mono text-[10px] text-fg-dim`}>{model.fold.open ? MAP.foldOpen : MAP.showAll(model.fold.rooms.map((r) => r.name).join(", "))}</button> : null}

      <h3 className={HEAD}>{MAP.keys}</h3>
      <button type="button" aria-label={`Keys, hostd: vault and model gateway${model.keys.chain ? `. Chain: ${model.keys.chain}` : ""}`} aria-expanded={same(sel, { k: "keys" })} onClick={() => select({ k: "keys" })} className={line({ k: "keys" })}>
        <span className="min-w-0 flex-1 truncate font-mono text-[10px] text-fg-dim">{visible(model.keys.chain) || MAP.keys}</span>
      </button>
      {model.provider.shown ? (
        <button type="button" aria-label={`Model provider: ${model.provider.text}`} aria-expanded={same(sel, { k: "provider" })} onClick={() => select({ k: "provider" })} className={`${line({ k: "provider" })} ml-5 font-mono text-[10.5px]`}>
          <span className="min-w-0 flex-1 truncate">{visible(model.provider.text)}</span>
        </button>
      ) : null}

      <div className="mt-3 flex gap-1.5">
        <button type="button" aria-label="Sentinel policy gate" aria-expanded={same(sel, { k: "wall", wall: "sentinel" })} onClick={() => select({ k: "wall", wall: "sentinel" })} className={`${line({ k: "wall", wall: "sentinel" })} flex-1 justify-center font-mono text-[10px] font-semibold tracking-[0.1em]`}>{MAP.sentinel}</button>
        <button type="button" aria-label="Smokescreen egress gate" aria-expanded={same(sel, { k: "wall", wall: "smokescreen" })} onClick={() => select({ k: "wall", wall: "smokescreen" })} className={`${line({ k: "wall", wall: "smokescreen" })} flex-1 justify-center font-mono text-[10px] font-semibold tracking-[0.1em]`}>{MAP.smoke}</button>
      </div>
    </div>
  );
}
