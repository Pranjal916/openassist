/* The rooms, in the middle: a box for each plugin's container, the edge service and the built-in tools, and the host each can reach on the right. A room that is busy is lit, one that is up
 * and still is solid, one that is down is dashed; a room that waits on a card has an amber edge. Rooms that nothing touched are one line, and past the limit the least recent share a row. */
import { roomState, type Room } from "../model";
import { same, type Sel } from "../sel";
import { MAP, ROOM_STATE_WORD } from "../words";
import type { MapModel, Row } from "./build";
import { HX, HX2, KX, RX1, RX2, SX } from "./geometry";
import { Node } from "./Node";
import { fit } from "./textfit";

type Props = { model: MapModel; sel: Sel | null; select: (s: Sel) => void; toggleRooms: () => void; reduced: boolean };

const BOX = "group-hover:stroke-line-hi group-data-[sel=true]:stroke-brand group-focus-visible:stroke-brand";

function RoomBox({ row, sel, select, reduced }: { row: Row; sel: Sel | null; select: (s: Sel) => void; reduced: boolean }) {
  const { room, y, state } = row;
  const fixed = room.kind === "edge" || room.kind === "builtin";
  const lit = state === "busy";
  const down = state === "stopped" || state === "unknown";
  const stroke = row.held ? "stroke-signal-solid" : lit ? "stroke-brand" : "stroke-line";
  const dash = down && !row.held ? "3 3" : undefined;
  const dot = lit ? "fill-brand stroke-brand" : down ? "fill-none stroke-fg-dimmer" : fixed ? "fill-fg-dimmer stroke-none" : "fill-none stroke-here";
  return (
    <Node id={`room:${room.key}`} label={`${room.name}, ${ROOM_STATE_WORD[state]}${row.held ? ", waiting on you" : ""}`} selected={same(sel, { k: "room", room: room.key })} onPress={() => select({ k: "room", room: room.key })}>
      <rect x={RX1} y={y - 15} width={RX2 - RX1} height={30} rx={9} strokeWidth={row.held ? 1.6 : 1} strokeDasharray={dash} className={`${lit ? "fill-brand-soft" : "fill-surface"} ${stroke} ${BOX}`} />
      {fixed ? <rect x={RX1 + 10} y={y - 3.5} width={7} height={7} rx={1.5} className={`${dot} ${lit && !reduced ? "working-pulse" : ""}`} />
        : <circle cx={RX1 + 14} cy={y} r={3.8} strokeWidth={1.4} strokeDasharray={down ? "2 2" : undefined} className={`${dot} ${lit && !reduced ? "working-pulse" : ""}`} />}
      <text x={RX1 + 26} y={y + 4} className={`text-[12px] font-semibold ${down ? "fill-fg-dimmer" : fixed && !lit ? "fill-fg-dim" : "fill-fg"}`}>{fit(room.name, 22)}</text>
      <text x={RX2 - 11} y={y + 4} textAnchor="end" className={`font-mono text-[10px] ${lit ? "fill-brand" : state === "idle" ? "fill-fg-dim" : "fill-fg-dimmer"}`}>{ROOM_STATE_WORD[state]}</text>
    </Node>
  );
}

function HostBoxView({ row, sel, select }: { row: Row; sel: Sel | null; select: (s: Sel) => void }) {
  const h = row.host;
  if (!h) return <text x={KX + 16} y={row.y + 3.5} className="fill-fg-dimmer font-mono text-[9.5px]">{MAP.noEgress}</text>;
  return (
    <Node id={`host:${row.room.key}`} label={`${h.text}, ${h.tag}`} selected={same(sel, { k: "host", room: row.room.key })} onPress={() => select({ k: "host", room: row.room.key })}>
      <rect x={HX} y={row.y - 13} width={HX2 - HX} height={26} rx={8} strokeWidth={h.lit ? 1.6 : 1} className={`fill-surface ${h.lit ? "stroke-brand" : "stroke-line"} ${BOX}`} />
      <text x={HX + 12} y={row.y + 4} className={`font-mono text-[10.5px] ${h.lit ? "fill-fg" : "fill-fg-dim"}`}>{fit(h.text, h.bytes ? 22 : 28)}{h.bytes ? ` · ${h.bytes}` : ""}</text>
      <text x={HX2 - 10} y={row.y + 4} textAnchor="end" className={`font-mono text-[9px] ${h.lan ? "fill-signal" : "fill-fg-dimmer"}`}>{h.tag}</text>
    </Node>
  );
}

/** What the folded rooms are, as the line says them: how many are up and still, how many are down. */
function foldWords(rooms: readonly Room[], read: { busy: ReadonlySet<string>; roomsRead: boolean }): string {
  const count: Record<string, number> = {};
  for (const r of rooms) { const s = roomState(r, read.busy, read.roomsRead); count[s] = (count[s] ?? 0) + 1; }
  const parts = ([["idle", "idle"], ["stopped", "stopped"], ["unknown", "not known"]] as const).flatMap(([k, w]) => (count[k] ? [`${count[k]} ${w}`] : []));
  return `+${parts.join(" · ") || `${rooms.length} more`}`;
}

export function Rooms({ model, sel, select, toggleRooms, reduced, roomsRead }: Props & { roomsRead: boolean }) {
  const noBusy = new Set<string>();
  return (
    <g>
      <text x={RX1} y={150} className="fill-fg-dimmer font-mono text-[9.5px] tracking-[0.1em]">{MAP.rooms}</text>
      <text x={HX} y={150} className="fill-fg-dimmer font-mono text-[9.5px] tracking-[0.1em]">{MAP.hosts}</text>
      {model.rows.map((row) => (
        <g key={row.room.key}>
          <line x1={SX + 5} y1={row.y} x2={RX1} y2={row.y} strokeWidth={1.2} className={row.busy ? "stroke-brand" : "stroke-line"} strokeOpacity={row.busy ? 0.6 : 1} />
          {row.egress ? <line x1={RX2} y1={row.y} x2={HX} y2={row.y} strokeWidth={1.2} className={row.busy ? "stroke-brand" : "stroke-line"} strokeOpacity={row.busy ? 0.6 : 1} /> : null}
          <RoomBox row={row} sel={sel} select={select} reduced={reduced} />
          <HostBoxView row={row} sel={sel} select={select} />
          {row.unwitnessed ? <text x={KX + 16} y={row.y - 17} className="fill-signal font-mono text-[9px]">{MAP.unwitnessed}</text> : null}
        </g>
      ))}
      {model.fold ? (
        <g role="button" tabIndex={0} aria-label={model.fold.open ? MAP.foldOpen : MAP.showAll(model.fold.rooms.map((r) => r.name).join(", "))} aria-expanded={model.fold.open} data-node="fold"
          className="group cursor-pointer outline-none" onClick={toggleRooms} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleRooms(); } }}>
          <rect x={RX1} y={model.fold.y - 11} width={RX2 - RX1} height={22} rx={11} className="fill-surface-2 group-focus-visible:stroke-brand" />
          <text x={RX1 + 12} y={model.fold.y + 4} className="fill-fg-dim font-mono text-[10px]">{model.fold.open ? MAP.foldOpen : foldWords(model.fold.rooms, { busy: noBusy, roomsRead })}</text>
          <path d={model.fold.open ? `M${RX2 - 18} ${model.fold.y + 2}l4-4 4 4` : `M${RX2 - 18} ${model.fold.y - 2}l4 4 4-4`} className="fill-none stroke-fg-dim" strokeWidth={1.5} />
        </g>
      ) : null}
    </g>
  );
}
