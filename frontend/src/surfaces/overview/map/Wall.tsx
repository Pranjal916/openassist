/* The two walls, the hero of the map. Sentinel is the policy gate every tool call meets: a mark on it for each of the last calls a room had (a refusal always among them), green for
 * allowed, amber for waiting on you, green with an amber edge once you said yes, red for refused. Smokescreen is the only way out: a mark for each connection a room made, red where the
 * proxy refused it, and the model lane through hostd's own slot. Quiet, the day's marks stay on the shut walls, dim. */
import { spanKey, type Mark } from "../model";
import { same, type Sel } from "../sel";
import { MAP, bytes, markLabel, spanTitle } from "../words";
import type { MapModel, Row } from "./build";
import { KW_TOP, KX, LY, SW_TOP, SX, smokeX, sentinelX } from "./geometry";
import { Node } from "./Node";

type Props = { model: MapModel; sel: Sel | null; select: (s: Sel) => void };

const MARK_FILL: Record<Mark["kind"], string> = {
  allowed: "fill-here", held: "fill-signal-solid", approved: "fill-here stroke-signal-solid", denied: "fill-stop", "sent-back": "fill-fg-dimmer",
};

function SentinelMarks({ row, model, sel, select }: Props & { row: Row }) {
  const n = row.sentinel.length;
  return (
    <g className={model.quiet ? "opacity-50" : ""}>
      {row.sentinel.map((m, i) => {
        const x = sentinelX(n - 1 - i);
        const refused = m.kind === "denied";
        const on = same(sel, { k: "span", key: m.key });
        return (
          <Node key={m.key} id={`mark:${m.key}`} label={markLabel(m)} selected={on} onPress={() => select({ k: "span", key: m.key })}>
            <rect x={x - 3} y={row.y - 25} width={11} height={26} className="fill-transparent" />
            <rect x={x} y={row.y - (refused ? 22 : 18)} width={refused ? 6 : 5} height={refused ? 19 : 13} rx={1.2} strokeWidth={1.4} data-kind={m.kind}
              className={`${MARK_FILL[m.kind]} group-data-[sel=true]:stroke-fg group-hover:stroke-fg group-focus-visible:stroke-brand`} />
          </Node>
        );
      })}
    </g>
  );
}

function SmokeMarks({ row, model, sel, select }: Props & { row: Row }) {
  const n = row.smoke.length;
  return (
    <g className={model.quiet ? "opacity-50" : ""}>
      {row.smoke.map((c, i) => {
        const x = smokeX(n - 1 - i);
        const target: Sel = c.span ? { k: "span", key: spanKey(c.span) } : { k: "cross", key: c.key };
        const bad = !c.allowed;
        const word = bad ? "refused" : c.error ? "failed" : "crossed";
        return (
          <Node key={c.key} id={`cross:${c.key}`} label={`${c.host}, ${word}${bytes(c.bytes) ? `, ${bytes(c.bytes)}` : ""}`} selected={same(sel, target)} onPress={() => select(target)}>
            <rect x={x - 3} y={row.y - 25} width={11} height={26} className="fill-transparent" />
            <rect x={x} y={row.y - (bad ? 22 : 18)} width={bad ? 6 : 5} height={bad ? 19 : 13} rx={1.2} strokeWidth={1.4}
              className={`${bad ? "fill-stop" : c.error ? "fill-fg-dimmer" : "fill-here"} group-data-[sel=true]:stroke-fg group-hover:stroke-fg group-focus-visible:stroke-brand`} />
          </Node>
        );
      })}
    </g>
  );
}

export function Walls({ model, sel, select }: Props) {
  const H = model.H;
  const lit = model.forwards.length > 0 && model.keys.lit;
  const flightRows = new Set(model.flights.filter((f) => !f.held).map((f) => f.rowY));
  const heldRows = new Set(model.flights.filter((f) => f.held).map((f) => f.rowY));
  return (
    <g>
      <text x={SX} y={SW_TOP - 24} textAnchor="middle" className="fill-fg font-mono text-[10.5px] font-semibold tracking-[0.16em]">{MAP.sentinel}</text>
      <text x={SX} y={SW_TOP - 11} textAnchor="middle" className="fill-fg-dim font-mono text-[9.5px]">{MAP.sentinelSub}</text>
      <text x={KX} y={16} textAnchor="middle" className="fill-fg font-mono text-[10.5px] font-semibold tracking-[0.16em]">{MAP.smoke}</text>
      <text x={KX} y={29} textAnchor="middle" className="fill-fg-dim font-mono text-[9.5px]">{model.smokeRead ? MAP.smokeSub : MAP.smokeUnread}</text>

      <Node id="wall:sentinel" label="Sentinel policy gate" selected={same(sel, { k: "wall", wall: "sentinel" })} onPress={() => select({ k: "wall", wall: "sentinel" })}>
        <rect x={SX - 12} y={SW_TOP - 4} width={24} height={H - SW_TOP - 8} className="fill-transparent" />
        <rect x={SX - 5} y={SW_TOP} width={10} height={H - SW_TOP - 14} rx={5} className={`fill-fg transition-opacity group-data-[sel=true]:fill-brand ${model.quiet ? "opacity-30" : ""}`} />
        {model.rows.map((r) => (
          <g key={r.room.key}>
            {flightRows.has(r.y) ? <rect x={SX - 6} y={r.y - 7} width={12} height={14} className="fill-surface" /> : null}
            {heldRows.has(r.y) ? <rect x={SX - 9} y={r.y - 12} width={18} height={24} rx={5} strokeWidth={2} className="fill-none stroke-signal-solid" /> : null}
          </g>
        ))}
      </Node>
      <Node id="wall:smokescreen" label="Smokescreen egress gate" selected={same(sel, { k: "wall", wall: "smokescreen" })} onPress={() => select({ k: "wall", wall: "smokescreen" })}>
        <rect x={KX - 12} y={KW_TOP - 4} width={24} height={H - KW_TOP - 8} className="fill-transparent" />
        <rect x={KX - 5} y={KW_TOP} width={10} height={H - KW_TOP - 14} rx={5} className={`fill-fg transition-opacity group-data-[sel=true]:fill-brand ${model.quiet ? "opacity-30" : ""}`} />
        <rect x={KX - 6} y={LY - 6} width={12} height={12} rx={3} strokeWidth={1.4} className={`fill-surface ${lit ? "fill-brand-soft stroke-brand" : "stroke-fg"}`} />
        {model.rows.filter((r) => r.egress).map((r) => (
          <rect key={r.room.key} x={KX - 6} y={r.y - 6} width={12} height={12} rx={3} strokeWidth={1.4}
            style={r.host?.lan ? { fill: "url(#oa-hatch)" } : undefined} className={`${r.host?.lan ? "" : "fill-surface"} ${r.host?.lit ? "fill-brand-soft stroke-brand" : "stroke-fg"}`} />
        ))}
      </Node>

      {model.rows.map((r) => (
        <g key={`m:${r.room.key}`}>
          <SentinelMarks row={r} model={model} sel={sel} select={select} />
          <SmokeMarks row={r} model={model} sel={sel} select={select} />
        </g>
      ))}
      {model.forwards.map((s, i) => {
        const x = smokeX(model.forwards.length - 1 - i);
        const key = spanKey(s);
        return (
          <Node key={key} id={`forward:${key}`} label={`${spanTitle(s)}, forwarded with its key through hostd`} selected={same(sel, { k: "span", key })} onPress={() => select({ k: "span", key })}>
            <rect x={x - 3} y={LY - 25} width={11} height={26} className="fill-transparent" />
            <rect x={x} y={LY - 18} width={5} height={13} rx={1.2} strokeWidth={1.4} className={`fill-here group-data-[sel=true]:stroke-fg group-hover:stroke-fg group-focus-visible:stroke-brand ${model.quiet ? "opacity-50" : ""}`} />
          </Node>
        );
      })}
    </g>
  );
}
