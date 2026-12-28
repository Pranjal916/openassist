/* THE MAP. Runs on the left send their calls through the Sentinel wall into rooms, whose only way out is the Smokescreen wall to a host; model calls go up to Keys and out through hostd's
 * own slot. It is drawn from `buildMap` at a moment, fixed in columns so that a busy day grows the page down and never sideways. On a phone it scrolls sideways in its own box, left edge
 * on the runs with the Sentinel in view. */
import { useEffect, useRef, useState } from "react";

import type { OverviewLive } from "../../../contract/wire";
import type { Sel } from "../sel";
import { MAP } from "../words";
import type { MapModel } from "./build";
import { AW, W } from "./geometry";
import { Keys } from "./Keys";
import { Particles } from "./particles";
import { Rooms } from "./Rooms";
import { Runs } from "./Runs";
import { Walls } from "./Wall";

type MapProps = {
  model: MapModel; read: OverviewLive; sel: Sel | null; select: (s: Sel) => void; toggleRooms: () => void; reduced: boolean;
  /** The details panel is beside the map: the drawing scales to the room that is left, whole, and does not hold a width of its own to scroll across. */
  docked: boolean;
};

/** The room the window gives beyond the map's own width goes to the runs column, so a run's title has the width there is and the rest of the map stays at the scale it was drawn. */
const MOST_EXTRA = 640;

export default function FlowMap({ model, read, sel, select, toggleRooms, reduced, docked }: MapProps) {
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(W);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver !== "function") return;
    const watch = new ResizeObserver(() => setRoom(el.clientWidth || W));
    watch.observe(el);
    setRoom(el.clientWidth || W);
    return () => watch.disconnect();
  }, []);
  const extra = Math.max(0, Math.min(MOST_EXTRA, Math.floor(room - W)));
  return (
    <div ref={box} className="overflow-x-auto [scrollbar-width:thin]" data-testid="map-scroll">
      <svg viewBox={`0 0 ${W + extra} ${model.H}`} role="group" aria-label={MAP.label} data-testid="map" data-quiet={model.quiet} className={`block h-auto w-full select-none ${docked ? "" : "min-w-[960px]"}`}>
        <defs>
          <pattern id="oa-hatch" width={4} height={4} patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width={4} height={4} style={{ fill: "var(--signal-soft)" }} /><line x1={0} y1={0} x2={0} y2={4} strokeWidth={1.6} style={{ stroke: "var(--signal-solid)" }} />
          </pattern>
        </defs>
        <Runs model={model} sel={sel} select={select} reduced={reduced} width={AW + extra} />
        <g transform={`translate(${extra} 0)`}>
          <Keys model={model} sel={sel} select={select} />
          <Rooms model={model} sel={sel} select={select} toggleRooms={toggleRooms} reduced={reduced} roomsRead={read.rooms_read} />
          <Walls model={model} sel={sel} select={select} />
          <Particles model={model} reduced={reduced} />
        </g>
      </svg>
    </div>
  );
}
