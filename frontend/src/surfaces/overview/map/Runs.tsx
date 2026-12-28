/* The runs, down the left: a card for each run going (or just ended), its readers nested under it. The colour is the run's, here and in its lane; the glyph says who started it (a clock:
 * the schedule); the line under the name says what it is in right now. */
import { shortTool } from "../../../kernel/lib/pluginName";
import { visible } from "../../../kernel/lib/visible";
import type { RunView } from "../model";
import { same, type Sel } from "../sel";
import { MAP, runName, runStatus } from "../words";
import { AX } from "./geometry";
import type { MapModel } from "./build";
import { Node } from "./Node";
import { fitPx } from "./textfit";

type Props = { model: MapModel; sel: Sel | null; select: (s: Sel) => void; reduced: boolean; width: number };

const PHASE_DOT: Record<RunView["phase"], string> = { running: "fill-brand", readers: "fill-brand", waiting: "fill-signal-solid", done: "fill-here" };

export function statusOf(v: RunView): string {
  const tool = v.flying?.tool ? shortTool(v.flying.tool, v.flying.plugin) : null;
  return runStatus(v.phase, v.run.state, { tool, last: v.flying?.last ?? null, readers: v.readers.filter((k) => k.phase !== "done").length }, v.refused);
}

function Clock({ x, y }: { x: number; y: number }) {
  return (
    <g className="fill-none stroke-fg-dim" strokeWidth={1.3} strokeLinecap="round">
      <circle cx={x} cy={y} r={5} /><path d={`M${x} ${y - 3}v3l2 1.4`} />
    </g>
  );
}

export function Runs({ model, sel, select, reduced, width }: Props) {
  /* The runs column is `width` wide; a title takes what is left of a card after the glyph before it and the light after it. */
  const right = AX + width;
  const pulse = (v: RunView): string => (!reduced && v.phase !== "done" ? "working-pulse" : "");
  return (
    <g>
      <text x={AX} y={46} className="fill-fg-dimmer font-mono text-[9.5px] tracking-[0.1em]">{MAP.runs}</text>
      {model.runs.length === 0 ? <text x={AX} y={76} className="fill-fg-dimmer text-[12px] font-medium">{MAP.noRuns}</text> : null}
      {model.runs.map(({ view: v, y, top }) => {
        const name = runName(v.run);
        const on = same(sel, { k: "run", trace: v.run.trace_id });
        const status = statusOf(v);
        if (top) {
          return (
            <Node key={v.run.trace_id} id={`run:${v.run.trace_id}`} label={`${name}, ${status}`} selected={on} onPress={() => select({ k: "run", trace: v.run.trace_id })} className={v.phase === "done" ? "opacity-70" : ""}>
              <title>{visible(name)}</title>
              <rect x={AX} y={y} width={width} height={42} rx={10}
                className={`fill-surface ${v.phase === "waiting" ? "stroke-signal-solid" : "stroke-line"} group-hover:stroke-line-hi group-data-[sel=true]:stroke-brand group-focus-visible:stroke-brand`} strokeWidth={v.phase === "waiting" ? 1.6 : 1} />
              <rect x={AX} y={y + 8} width={3} height={26} rx={1.5} style={{ fill: `var(--c${v.colour})` }} />
              {v.scheduled ? <Clock x={AX + 17} y={y + 15} /> : <path d={`M${AX + 12} ${y + 10}h10v7.5h-6l-3 2.6v-2.6h-1z`} className="fill-none stroke-fg-dim" strokeWidth={1.3} strokeLinecap="round" />}
              <circle cx={right - 13} cy={y + 14} r={3.6} className={`${PHASE_DOT[v.phase]} ${pulse(v)}`} />
              <text x={AX + 29} y={y + 18} className="fill-fg text-[13px] font-semibold">{fitPx(name, width - 29 - 24, 13, 600)}</text>
              <text x={AX + 12} y={y + 34} className={`font-mono text-[10px] ${v.phase === "waiting" ? "fill-signal" : v.phase === "done" ? (v.refused ? "fill-stop" : "fill-fg-dimmer") : "fill-brand"}`}>{fitPx(status, width - 24, 10, 400, true)}</text>
            </Node>
          );
        }
        const sub = v.phase === "done" ? (v.refused ? `${v.refused} refused` : "returned") : v.phase === "waiting" ? "needs you" : "running";
        return (
          <Node key={v.run.trace_id} id={`run:${v.run.trace_id}`} label={`Reader ${name}, ${sub}`} selected={on} onPress={() => select({ k: "run", trace: v.run.trace_id })}>
            <title>{visible(name)}</title>
            <rect x={AX + 18} y={y} width={width - 18} height={24} rx={8} className="fill-surface stroke-line group-hover:stroke-line-hi group-data-[sel=true]:stroke-brand group-focus-visible:stroke-brand" />
            <circle cx={AX + 29} cy={y + 12} r={3.2} style={{ fill: `var(--c${v.colour})` }} />
            <text x={AX + 38} y={y + 16} className="fill-fg text-[12px] font-semibold">{fitPx(name, width - 18 - 38 - 12 - (sub.length * 6.2 + 8), 12, 600)}</text>
            <text x={right - 9} y={y + 16} textAnchor="end" className={`font-mono text-[10px] ${v.refused && v.phase === "done" ? "fill-stop" : v.phase === "waiting" ? "fill-signal" : "fill-fg-dimmer"}`}>{sub}</text>
          </Node>
        );
      })}
      {/* The spine: the line from a run down to each reader it started. */}
      {model.runs.filter((s) => s.top && s.view.readers.length).map(({ view: v, y }) => {
        const mine = model.runs.filter((r) => !r.top && r.parentY === y).map((r) => r.y + 12);
        const extra = model.readers.filter((r) => r.parentY === y).map((r) => r.y + 10);
        const ys = [...mine, ...extra];
        return <path key={v.run.trace_id} className="fill-none stroke-fg-dimmer" strokeDasharray="3 3" strokeWidth={1.2} d={`M${AX + 8} ${y + 42}V${ys[ys.length - 1] ?? y + 42}${ys.map((h) => `M${AX + 8} ${h}H${AX + 18}`).join("")}`} />;
      })}
      {model.readers.map((r) => (
        <Node key={`more:${r.parent}`} id={`readers:${r.parent}`} label={`${r.n} more readers`} selected={same(sel, { k: "run", trace: r.parent })} onPress={() => select({ k: "run", trace: r.parent })}>
          <rect x={AX + 18} y={r.y} width={width - 18} height={20} rx={10} className="fill-surface-2" />
          <text x={AX + 30} y={r.y + 14} className="fill-fg-dim font-mono text-[10px]">{MAP.moreReaders(r.n)}</text>
        </Node>
      ))}
      {model.moreRuns ? (
        <g>
          <rect x={AX} y={model.moreRuns.y} width={width} height={22} rx={11} className="fill-surface-2" />
          <text x={AX + 14} y={model.moreRuns.y + 15} className="fill-fg-dim font-mono text-[10px]">{MAP.moreRuns(model.moreRuns.n)}</text>
        </g>
      ) : null}
    </g>
  );
}
