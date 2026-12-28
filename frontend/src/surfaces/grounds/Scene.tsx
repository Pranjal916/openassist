/* The plate, as a card model (`docs/specs/6-interface.md`): straight-on fronts, a short extrusion, a flat shadow. Every building is a real part
 * of the system and is drawn from `Plan`; nothing here moves. Windows light when work is in a place, which is the one thing a building does.
 * Colours are the `--map-*` tokens through the `.map-*` classes in index.css, so both themes are one drawing. */
import { memo, useEffect, useState, type KeyboardEvent, type ReactNode } from "react";

import type { Lot, Plan } from "./layout";
import type { PlaceId } from "./where";

/** An arch of the logo's curve, standing on (x, y): `w` wide, `h` tall. */
const arch = (x: number, y: number, w: number, h: number): string => {
  const l = x - w / 2; const r = x + w / 2; const top = y - h;
  return `M${l} ${y}C${l} ${y - h * 0.47} ${x - w * 0.27} ${top} ${x} ${top}S${r} ${y - h * 0.47} ${r} ${y}Z`;
};

/** A block: front, top and side, with its shadow on the ground. (x, y) is the middle of its foot. */
function Block({ x, y, w, h, d, children }: { x: number; y: number; w: number; h: number; d: number; children?: ReactNode }) {
  const l = x - w / 2; const r = x + w / 2; const t = y - h; const dy = d * 0.62;
  return (
    <>
      <path className="map-shadow" d={`M${l + 2} ${y}H${r}L${r + d + h * 0.34} ${y + 1 - dy * 0.1}L${r + d} ${y - dy}Z`} />
      <path className="map-side" d={`M${r} ${t}l${d} ${-dy}V${y - dy}L${r} ${y}Z`} />
      <path className="map-top" d={`M${l} ${t}l${d} ${-dy}H${r + d}L${r} ${t}Z`} />
      <rect className="map-front" x={l} y={t} width={w} height={h} />
      {children}
    </>
  );
}

function Chats({ x, y, s }: Spec) {
  const w = 126 * s; const h = 60 * s;
  return (
    <Block x={x} y={y} w={w} h={h} d={13 * s}>
      {[-2, -1, 1, 2].map((at) => <path key={at} className="map-glass" d={arch(x + at * 24 * s - Math.sign(at) * 3 * s, y - 13 * s, 15 * s, 32 * s)} />)}
      <path className="map-door" d={arch(x, y, 19 * s, 42 * s)} />
    </Block>
  );
}

function Memory({ x, y, s }: Spec) {
  const w = 84 * s; const h = 104 * s;
  return (
    <>
      <Block x={x + 4 * s} y={y - h} w={46 * s} h={16 * s} d={10 * s} />
      <Block x={x} y={y} w={w} h={h} d={13 * s}>
        {[0, 1, 2, 3, 4].map((row) => [-1, 0, 1].map((col) => (
          row === 4 && col === 0 ? null
            : <rect key={`${row}:${col}`} className="map-glass" x={x + col * 25 * s - 10 * s} y={y - h + (11 + row * 18) * s} width={20 * s} height={8 * s} />
        )))}
        <path className="map-door" d={arch(x, y, 17 * s, 27 * s)} />
      </Block>
    </>
  );
}

/** The real time, on the tower: the one dial here, and a truthful one. It moves as a clock moves, once a minute. */
function useMinute(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

function Tasks({ x, y, s }: Spec) {
  const now = useMinute();
  const w = 50 * s; const h = 124 * s; const cy = y - h + 26 * s; const r = 14 * s;
  const hand = (turns: number, len: number) => ({ x2: x + Math.sin(turns * 2 * Math.PI) * len, y2: cy - Math.cos(turns * 2 * Math.PI) * len });
  return (
    <>
      <Block x={x + 44 * s} y={y} w={52 * s} h={34 * s} d={11 * s}>
        <rect className="map-glass" x={x + 28 * s} y={y - 24 * s} width={32 * s} height={9 * s} />
      </Block>
      <Block x={x} y={y} w={w} h={h} d={12 * s}>
        <circle className="map-glass" cx={x} cy={cy} r={r} />
        <circle className="map-dial" cx={x} cy={cy} r={r - 2 * s} />
        <line className="map-hand" x1={x} y1={cy} {...hand(((now.getHours() % 12) + now.getMinutes() / 60) / 12, 6.5 * s)} />
        <line className="map-hand" x1={x} y1={cy} {...hand(now.getMinutes() / 60, 9.5 * s)} />
        <path className="map-door" d={arch(x, y, 19 * s, 40 * s)} />
      </Block>
    </>
  );
}

function Vault({ x, y, s }: Spec) {
  const w = 90 * s; const h = 66 * s; const cy = y - h / 2 - 2 * s;
  return (
    <>
      <Block x={x} y={y} w={104 * s} h={7 * s} d={10 * s} />
      <Block x={x} y={y - 7 * s} w={w} h={h - 7 * s} d={15 * s}>
        <circle className="map-glass" cx={x} cy={cy} r={21 * s} />
        <circle className="map-dial" cx={x} cy={cy} r={17 * s} />
        <circle className="map-pip" cx={x} cy={cy} r={3.2 * s} />
      </Block>
    </>
  );
}

function Box({ x, y, s }: Spec) {
  const w = 92 * s; const h = 46 * s; const t = y - h;
  const teeth = [0, 1, 2].map((at) => {
    const l = x - w / 2 + (at * w) / 3; const r = l + w / 3;
    return `M${l} ${t}L${l} ${t - 15 * s}L${r} ${t}Z`;
  }).join("");
  return (
    <Block x={x} y={y} w={w} h={h} d={12 * s}>
      <path className="map-front" d={teeth} />
      <rect className="map-door" x={x - 22 * s} y={y - 30 * s} width={44 * s} height={30 * s} />
      {[1, 2, 3].map((at) => <line key={at} className="map-seam" x1={x - 22 * s} x2={x + 22 * s} y1={y - 30 * s + at * 7.5 * s} y2={y - 30 * s + at * 7.5 * s} />)}
    </Block>
  );
}

function Room({ x, y, s, letter, mast }: Spec & { letter: string; mast: boolean }) {
  const w = 74 * s; const h = 56 * s; const t = y - h;
  return (
    <>
      <Block x={x} y={y} w={w + 14 * s} h={5 * s} d={9 * s} />
      {mast ? (
        <>
          <line className="map-mast" x1={x + w / 2 - 12 * s} x2={x + w / 2 - 12 * s} y1={t - 2} y2={t - 25 * s} />
          <circle className="map-pip" cx={x + w / 2 - 12 * s} cy={t - 26 * s} r={2.4 * s} />
        </>
      ) : null}
      <Block x={x} y={y - 5 * s} w={w} h={h - 5 * s} d={12 * s}>
        <path className="map-door" d={arch(x, y - 5 * s, 28 * s, 37 * s)} />
        <text className="map-letter" x={x} y={y - 13 * s} textAnchor="middle" fontSize={13 * s}>{letter}</text>
      </Block>
    </>
  );
}

function Plot({ x, y, s, more }: Spec & { more: boolean }) {
  return (
    <>
      <rect className="map-plot" x={x - 44 * s} y={y - 50 * s} width={88 * s} height={46 * s} rx={10 * s} />
      {more ? (
        [-9, 0, 9].map((dx) => <circle key={dx} className="map-pip-quiet" cx={x + dx * s} cy={y - 27 * s} r={2.2 * s} />)
      ) : (
        <path className="map-mast" d={`M${x} ${y - 35 * s}v${16 * s}M${x - 8 * s} ${y - 27 * s}h${16 * s}`} />
      )}
    </>
  );
}

type Spec = { x: number; y: number; s: number };

/** The wall and the gate. The arch is the logo at the scale of a building: the opening is real, a figure on the avenue walks through it. */
function Wall({ plan }: { plan: Plan }) {
  const s = plan.scale; const y = plan.wallY; const x = plan.avenue;
  const h = 26 * s; const d = 12 * s; const dy = d * 0.62;
  const l = plan.plate.x + 26 * s; const r = plan.plate.x + plan.plate.w - 26 * s;
  const gapL = x - 49 * s; const gapR = x + 49 * s;
  const outerH = 124 * s; const outerW = 104 * s; const openW = 56 * s; const openH = 90 * s;
  const seams: number[] = [];
  for (let at = l + 96 * s; at < r - 40 * s; at += 96 * s) if (at < gapL - 20 * s || at > gapR + 20 * s) seams.push(at);
  return (
    <>
      <path className="map-shadow" d={`M${l} ${y}H${gapL}l${d + 12 * s} ${10 * s}H${l + 12 * s}ZM${gapR} ${y}H${r}l${d + 12 * s} ${10 * s}H${gapR + 12 * s}Z`} />
      {[[l, gapL], [gapR, r]].map(([a, b]) => (
        <g key={a}>
          <path className="map-top" d={`M${a} ${y - h}l${d} ${-dy}H${(b as number) + d}L${b} ${y - h}Z`} />
          <rect className="map-front" x={a} y={y - h} width={(b as number) - (a as number)} height={h} />
        </g>
      ))}
      {seams.map((at) => <line key={at} className="map-seam" x1={at} x2={at} y1={y - h} y2={y} />)}
      <path className="map-side" d={`M${r} ${y - h}l${d} ${-dy}v${h}L${r} ${y}Z`} />
      <path className="map-side" d={arch(x + d, y - dy, outerW, outerH)} />
      <path className="map-gate" fillRule="evenodd" d={`${arch(x, y, outerW, outerH)}${arch(x, y + 1, openW, openH)}`} />
      <path className="map-opening" d={arch(x, y, openW, openH)} />
      <path className="map-reveal" d={arch(x + d * 0.55, y - dy * 0.55, openW, openH)} />
    </>
  );
}

function Lens({ plan, on }: { plan: Plan; on: boolean }) {
  const s = plan.scale; const x = plan.avenue; const y = plan.wallY - 106 * s;
  return (
    <>
      <circle className="map-glass" cx={x} cy={y} r={6.5 * s} />
      <circle className={on ? "map-eye" : "map-eye-off"} cx={x} cy={y} r={3.2 * s} />
    </>
  );
}

export type Tap = (place: PlaceId) => void;

function Hit({ lot, plan, label, selected, onTap, to }: { lot: Lot; plan: Plan; label: string; selected: boolean; onTap?: Tap; to?: () => void }) {
  const s = plan.scale; const w = 120 * s; const h = 150 * s;
  const open = () => { if (to) to(); else if (lot.id !== "add" && lot.id !== "more") onTap?.(lot.id); };
  const key = (event: KeyboardEvent) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(); } };
  return (
    <g role="button" tabIndex={0} aria-label={label} className="map-hit" onClick={open} onKeyDown={key} data-place={lot.id}>
      <rect x={lot.x - w / 2} y={lot.base - h + 44 * s} width={w} height={h} fill="transparent" />
      <rect className={`map-ring ${selected ? "map-ring-on" : ""}`} x={lot.x - w / 2 + 6} y={lot.street + 13 * s + 1} width={w - 12} height={22} rx={8} />
    </g>
  );
}

export type Word = { lit: boolean; label: string; letter?: string; mast?: boolean; name?: string };

export const Scene = memo(function Scene({ plan, words, sentinelOn, selected, onTap, onAdd }: {
  plan: Plan; words: Record<string, Word>; sentinelOn: boolean; selected: string | null; onTap: Tap; onAdd: (lot: Lot) => void;
}) {
  const s = plan.scale; const { plate } = plan;
  const street = 26 * s; const aveW = 34 * s;
  const backTop = Math.min(...plan.streets.map((one) => one.y));
  const homeBottom = Math.max(...plan.streets.map((one) => one.y));
  return (
    <>
      <rect className="map-edge" x={plate.x} y={plate.y + 9} width={plate.w} height={plate.h} rx={30} />
      <rect className="map-ground" x={plate.x} y={plate.y} width={plate.w} height={plate.h} rx={30} />
      {plan.streets.map((one) => <rect key={one.y} className="map-street" x={one.from} y={one.y - street / 2} width={one.to - one.from} height={street} rx={street / 2} />)}
      <rect className="map-street" x={plan.avenue - aveW / 2} y={backTop - street / 2} width={aveW} height={homeBottom - backTop + street} rx={aveW / 2} />
      {plan.trees.map((tree) => (
        <g key={`${tree.x}:${tree.y}`}>
          <path className="map-tree" d={arch(tree.x, tree.y, 25 * tree.size, 60 * tree.size)} />
        </g>
      ))}
      {plan.lots.filter((lot) => lot.side === "rooms").map((lot) => <Place key={lot.id} lot={lot} s={s} word={words[lot.id]} />)}
      <Wall plan={plan} />
      <Lens plan={plan} on={sentinelOn} />
      {plan.lots.filter((lot) => lot.side === "home").map((lot) => <Place key={lot.id} lot={lot} s={s} word={words[lot.id]} />)}
      {plan.lots.map((lot) => {
        const word = words[lot.id];
        return <text key={lot.id} className="map-label" x={lot.x} y={lot.street + street / 2 + 15} textAnchor="middle">{word?.name ?? lot.name}</text>;
      })}
      <text className="map-label" x={plan.avenue + 28 * s} y={plan.wallY + 20} textAnchor="start">Sentinel</text>
      <g className="map-here">
        <text className="map-caption" x={plate.x + 22} y={plate.y + plate.h - 14}>Your machine</text>
      </g>
      {plan.lots.map((lot) => (
        <Hit key={lot.id} lot={lot} plan={plan} label={words[lot.id]?.label ?? lot.name} selected={selected === lot.id}
          onTap={onTap} to={lot.kind === "add" || lot.kind === "more" ? () => onAdd(lot) : undefined} />
      ))}
      <g role="button" tabIndex={0} aria-label={words.gate?.label ?? "Sentinel"} className="map-hit" data-place="gate"
        onClick={() => onTap("gate")}
        onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onTap("gate"); } }}>
        <rect x={plan.avenue - 56 * s} y={plan.wallY - 128 * s} width={124 * s} height={154 * s} fill="transparent" />
        <rect className={`map-ring ${selected === "gate" ? "map-ring-on" : ""}`} x={plan.avenue + 22 * s} y={plan.wallY + 5} width={64} height={22} rx={8} />
      </g>
    </>
  );
});

function Place({ lot, s, word }: { lot: Lot; s: number; word?: Word }) {
  const spec = { x: lot.x, y: lot.base, s };
  const body = (() => {
    switch (lot.kind) {
      case "chats": return <Chats {...spec} />;
      case "memory": return <Memory {...spec} />;
      case "tasks": return <Tasks {...spec} />;
      case "vault": return <Vault {...spec} />;
      case "box": return <Box {...spec} />;
      case "room": return <Room {...spec} letter={word?.letter ?? ""} mast={!!word?.mast} />;
      case "add": return <Plot {...spec} more={false} />;
      case "more": return <Plot {...spec} more />;
    }
  })();
  return <g className={word?.lit ? "map-lit" : undefined}>{body}</g>;
}
