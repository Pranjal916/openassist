/* Empty-state art: the Grounds' card model at the size of a sentence (`docs/specs/6-interface.md`). One small still scene per place, monochrome
 * with one blue pip, drawn from the same arch as the logo. No mascot, nothing moves. Decorative, so it is silent; the words beside it speak.
 * Colours are the `--map-*` tokens through the `.map-*` classes, so light and dark are one drawing. */
import { createContext, type ReactNode } from "react";

const ARCH = (x: number, y: number, w: number, h: number) =>
  `M${x - w / 2} ${y}C${x - w / 2} ${y - h * 0.47} ${x - w * 0.27} ${y - h} ${x} ${y - h}S${x + w / 2} ${y - h * 0.47} ${x + w / 2} ${y}Z`;

export type Art = "door" | "chat" | "memory" | "tasks" | "rooms" | "vault" | "gate" | "activity";

const Pip = ({ x, y }: { x: number; y: number }) => <circle cx={x} cy={y} r={3.2} className="art-pip" />;

/** A block on the ground at (x, 66): front, top, side and a shadow. */
function Block({ x, w, h, d = 8, children }: { x: number; w: number; h: number; d?: number; children?: ReactNode }) {
  const l = x - w / 2; const r = x + w / 2; const t = 66 - h; const dy = d * 0.62;
  return (
    <>
      <path className="map-shadow" d={`M${l} 66H${r}L${r + d + h * 0.3} 66.6L${r + d} ${66 - dy}Z`} />
      <path className="map-side" d={`M${r} ${t}l${d} ${-dy}V${66 - dy}L${r} 66Z`} />
      <path className="map-top" d={`M${l} ${t}l${d} ${-dy}H${r + d}L${r} ${t}Z`} />
      <rect className="map-front" x={l} y={t} width={w} height={h} />
      {children}
    </>
  );
}

const SCENES: Record<Art, ReactNode> = {
  door: (
    <>
      <path className="map-side" d={ARCH(86, 62, 44, 52)} />
      <path className="map-front" fillRule="evenodd" d={`${ARCH(80, 66, 44, 56)}${ARCH(80, 66.5, 24, 40)}`} />
      <Pip x={80} y={54} />
    </>
  ),
  chat: (
    <Block x={80} w={72} h={32}>
      {[-1, 1].map((at) => <path key={at} className="map-glass" d={ARCH(80 + at * 22, 58, 9, 18)} />)}
      <path className="map-door" d={ARCH(80, 66, 12, 24)} />
      <Pip x={80} y={58} />
    </Block>
  ),
  memory: (
    <Block x={80} w={46} h={52}>
      {[0, 1, 2, 3].map((row) => [-1, 1].map((col) => <rect key={`${row}${col}`} className="map-glass" x={80 + col * 11 - 8} y={20 + row * 10} width={16} height={5} />))}
      <Pip x={69} y={60} />
    </Block>
  ),
  tasks: (
    <Block x={80} w={30} h={56}>
      <circle className="map-glass" cx={80} cy={24} r={9} />
      <path className="map-hand" d="M80 24v-5.5M80 24l3.5 2" />
      <path className="map-door" d={ARCH(80, 66, 12, 24)} />
      <Pip x={80} y={58} />
    </Block>
  ),
  rooms: (
    <>
      <Block x={52} w={38} h={30}><path className="map-door" d={ARCH(52, 66, 14, 22)} /></Block>
      <Block x={108} w={38} h={30}><path className="map-door" d={ARCH(108, 66, 14, 22)} /></Block>
      <rect className="map-plot" x={60} y={32} width={40} height={34} rx={7} />
      <Pip x={80} y={50} />
    </>
  ),
  vault: (
    <Block x={80} w={56} h={40} d={10}>
      <circle className="map-glass" cx={80} cy={46} r={14} />
      <circle className="map-front" cx={80} cy={46} r={11} />
      <Pip x={80} y={46} />
    </Block>
  ),
  gate: (
    <>
      <rect className="map-front" x={20} y={46} width={120} height={20} />
      <path className="map-side" d={ARCH(86, 62, 44, 52)} />
      <path className="map-front" fillRule="evenodd" d={`${ARCH(80, 66, 44, 56)}${ARCH(80, 66.5, 24, 40)}`} />
      <Pip x={80} y={58} />
    </>
  ),
  activity: (
    <>
      <path className="map-mast" d="M24 62H136" />
      {[46, 66, 94, 114].map((x) => <circle key={x} className="map-pip-quiet" cx={x} cy={62} r={2} />)}
      <path className="map-door" d={ARCH(80, 62, 24, 34)} />
      <Pip x={80} y={52} />
    </>
  ),
};

export function Illustration({ art, className = "" }: { art: Art; className?: string }) {
  return (
    <svg viewBox="0 0 160 76" width={160} height={76} aria-hidden="true" focusable="false" className={className}>
      <ellipse cx="80" cy="67" rx="72" ry="4" className="map-street" />
      {SCENES[art]}
    </svg>
  );
}

/** Which scene a door's empty state shows, by the view it is in. */
export const ART_OF: Record<string, Art> = {
  chat: "chat", data: "memory", automation: "tasks", plugins: "rooms", vault: "vault", approvals: "gate", runs: "activity", today: "door", spaces: "rooms",
};

/** The scene for the door a screen is in, set by `ViewProvider`, so an empty state needs no prop to get its own art. */
export const ArtContext = createContext<Art>("door");
