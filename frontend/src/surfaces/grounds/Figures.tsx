/* The figures: real running work, one per open run. A figure is the logo turned inside out, a solid arch with the pip for an eye. It walks
 * only when a read said the work moved, along the streets and through the gate, and never for longer than `LONGEST_MS`. With reduced
 * motion it is simply where it is. While nothing walks there is no animation frame running at all.
 *
 * The walking writes `transform` straight to the element: sixty React renders a second would be the expensive way to move one dot. */
import { useEffect, useLayoutEffect, useRef, type KeyboardEvent } from "react";

import { along, doorOf, lengthOf, walk, type Plan, type Point } from "./layout";
import type { Figure } from "./read";
import type { PlaceId } from "./where";

const SPEED = 0.2; // units a millisecond
const LONGEST_MS = 1600;
const SHOWN_AT_GATE = 5;
const SHOWN_AT_DOOR = 4;

const stillPlease = (): boolean => document.documentElement.dataset.motion === "reduced"
  || (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches);

export type Stand = { figure: Figure; at: Point };

/** Where each figure stands: a queue down the avenue at the gate, side by side at a door. Past what fits they are counted, and the place's
 *  panel and the list hold them all. */
export function standings(plan: Plan, figures: readonly Figure[]): { stands: Stand[]; over: { at: Point; n: number }[] } {
  const groups = new Map<PlaceId, Figure[]>();
  for (const figure of figures) groups.set(figure.spot.place, [...(groups.get(figure.spot.place) ?? []), figure]);
  const stands: Stand[] = []; const over: { at: Point; n: number }[] = [];
  const gap = 19 * Math.max(plan.scale, 0.85);
  for (const [place, here] of groups) {
    const door = doorOf(plan, place);
    const room = place === "gate" ? SHOWN_AT_GATE : SHOWN_AT_DOOR;
    here.slice(0, room).forEach((figure, i) => {
      stands.push({ figure, at: place === "gate" ? { x: door.x, y: door.y + i * gap } : { x: door.x + (i - (Math.min(here.length, room) - 1) / 2) * gap, y: door.y } });
    });
    if (here.length > room) over.push({ at: place === "gate" ? { x: door.x + 22, y: door.y + (room - 1) * gap } : { x: door.x + (room / 2 + 0.3) * gap, y: door.y }, n: here.length - room });
  }
  return { stands, over };
}

function Walker({ stand, plan, selected, onTap }: { stand: Stand; plan: Plan; selected: boolean; onTap: (figure: Figure) => void }) {
  const { figure, at } = stand;
  const node = useRef<SVGGElement>(null);
  const was = useRef<Point | null>(null);
  const frame = useRef(0);
  const body = useRef<SVGGElement>(null);

  useLayoutEffect(() => {
    const el = node.current;
    if (!el) return;
    const put = (p: Point) => { el.setAttribute("transform", `translate(${p.x} ${p.y})`); was.current = p; };
    const from = was.current;
    cancelAnimationFrame(frame.current);
    if (!from || stillPlease() || (from.x === at.x && from.y === at.y)) { put(at); return; }
    const path = walk(plan, from, at);
    const length = lengthOf(path);
    const span = Math.min(LONGEST_MS, length / SPEED);
    const start = performance.now();
    const facing = at.x < from.x ? -1 : 1;
    body.current?.querySelector(".map-figure-eye")?.setAttribute("transform", facing < 0 ? "translate(-2.8 0)" : "");
    el.classList.add("map-walking");
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / span);
      put(along(path, length * (1 - (1 - t) ** 2)));
      if (t < 1) frame.current = requestAnimationFrame(step);
      else el.classList.remove("map-walking");
    };
    frame.current = requestAnimationFrame(step);
  }, [at, at.x, at.y, plan]);
  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  const s = Math.max(plan.scale, 0.9) * (figure.kind === "child" ? 0.86 : 1.14);
  const key = (event: KeyboardEvent) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onTap(figure); } };
  const label = `${figure.title || "A run"}. ${figure.spot.doing}`;
  const tone = figure.spot.tone;
  return (
    <g ref={node} role="button" tabIndex={0} aria-label={label} onClick={() => onTap(figure)} onKeyDown={key} data-figure={figure.id}
      className={`map-figure map-${tone} ${figure.ending ? `map-end-${figure.ending}` : ""}`}>
      <circle r={22} fill="transparent" cy={-8} />
      <ellipse className="map-figure-shadow" cx={2} cy={0.5} rx={7 * s} ry={2.2 * s} />
      <g ref={body} className="map-figure-body">
        {selected ? <circle className="map-figure-ring" cy={-9 * s} r={15 * s} /> : null}
        {/* A gumdrop on two feet with the pip for an eye, which looks the way it last walked. A scheduled task is squarer in the shoulder. */}
        <rect className="map-foot map-foot-l" x={-4.6 * s} y={-1.8 * s} width={3.6 * s} height={2.6 * s} rx={1.3 * s} />
        <rect className="map-foot map-foot-r" x={1 * s} y={-1.8 * s} width={3.6 * s} height={2.6 * s} rx={1.3 * s} />
        <path className="map-figure-arch" d={figure.kind === "job"
          ? `M${-7 * s} ${-1 * s}V${-11.5 * s}a${4 * s} ${4 * s} 0 0 1 ${4 * s}-${4 * s}h${6 * s}a${4 * s} ${4 * s} 0 0 1 ${4 * s} ${4 * s}V${-1 * s}Z`
          : `M${-7 * s} ${-2 * s}a${1 * s} ${1 * s} 0 0 0 ${1 * s} ${1 * s}h${12 * s}a${1 * s} ${1 * s} 0 0 0 ${1 * s}-${1 * s}V${-8.5 * s}a${7 * s} ${7 * s} 0 0 0-${14 * s} 0Z`} />
        <circle className="map-figure-eye" cx={1.4 * s} cy={-9 * s} r={2.6 * s} />
      </g>
    </g>
  );
}

export function Figures({ plan, figures, selected, onTap }: { plan: Plan; figures: readonly Figure[]; selected: string | null; onTap: (figure: Figure) => void }) {
  const { stands, over } = standings(plan, figures);
  return (
    <>
      {stands.map((stand) => <Walker key={stand.figure.id} stand={stand} plan={plan} selected={selected === stand.figure.id} onTap={onTap} />)}
      {over.map(({ at, n }) => <text key={`${at.x}:${at.y}`} className="map-label" x={at.x} y={at.y - 3} textAnchor="start">+{n}</text>)}
    </>
  );
}
