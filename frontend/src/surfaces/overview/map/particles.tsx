/* What is in the air: a call under way and the dot that waits for the Sentinel, and the curve it took from its run. Never a click target. The bus says a call has begun and the span says it
 * ended; between, the dot waits at the wall (amber and ringed where the call is held for you, brand-coloured where it is being decided), and a model call waits at Keys. Reduced motion
 * keeps the dots and drops the pulse: there is no travel to drop, because a dot is drawn where the call is, not where it is going. */
import { AR, KB, LY, WL, curve, riser } from "./geometry";
import type { MapModel } from "./build";

export function Particles({ model, reduced }: { model: MapModel; reduced: boolean }) {
  return (
    <g pointerEvents="none">
      {model.flights.map((f) => (
        <g key={`${f.trace}|${f.room}|${f.held}`} data-flight={f.held ? "held" : "deciding"}>
          <path d={curve(AR, f.callerY, WL, f.rowY)} fill="none" strokeWidth={1.1} strokeOpacity={f.held ? 0.85 : 0.45} className={f.held ? "stroke-signal-solid" : ""} style={f.held ? undefined : { stroke: `var(--c${f.colour})` }} />
          <g transform={`translate(${WL} ${f.rowY})`}>
            <circle r={8} fill="none" strokeWidth={1.6} className={`${f.held ? "stroke-signal-solid" : "stroke-brand"} ${reduced ? "" : "animate-ping [transform-box:fill-box] [transform-origin:center]"}`} />
            <circle r={5} style={{ fill: `var(--c${f.colour})`, stroke: `var(--c${f.colour})` }} />
          </g>
        </g>
      ))}
      {model.modelFlights.map((f) => (
        <g key={`m:${f.trace}`} data-flight="model">
          <path d={f.callerY - LY < 60 ? curve(AR, f.callerY, KB.x, LY) : riser(f.callerY)} fill="none" strokeWidth={1.1} strokeOpacity={0.45} strokeDasharray="2 3" style={{ stroke: `var(--c${f.colour})` }} />
          <g transform={`translate(${KB.x} ${LY})`}>
            <circle r={8} fill="none" strokeWidth={1.6} className={`stroke-brand ${reduced ? "" : "animate-ping [transform-box:fill-box] [transform-origin:center]"}`} />
            <rect x={-4.6} y={-4.6} width={9.2} height={9.2} transform="rotate(45)" style={{ fill: `var(--c${f.colour})` }} />
          </g>
        </g>
      ))}
    </g>
  );
}
