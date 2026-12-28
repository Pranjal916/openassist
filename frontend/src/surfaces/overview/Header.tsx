/* THE HEADER LINE: the name, a light, and one sentence about what the machine is doing, with the needs-you chip and the legend at its right. The light is the live link's, and says so: lit
 * and breathing while a run works, amber while one waits on you, a ring in a replay, grey when quiet. A link that is not live says updates are paused instead of showing a stale line as current. */
import { useEffect, useRef, useState, type ReactNode, type Ref } from "react";

import { useStream } from "../../kernel/lib/stream";
import { useReducedMotion } from "./motion";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { HEAD, LEGEND, PAGE } from "./words";

export type Line = { kind: "quiet"; lastRun: number | null; next: number | null } | { kind: "live"; working: number; needs: number; held: number } | { kind: "past"; at: string; working: number; asked: number } | { kind: "recorded"; title: string };

const TEXT = "text-body text-fg-dimmer";

function Sentence({ line }: { line: Line }) {
  if (line.kind === "quiet") {
    return <>{HEAD.quiet}{line.lastRun !== null ? ` · ${HEAD.lastRun(line.lastRun)}` : ` · ${HEAD.never}`}{line.next !== null ? `, ${HEAD.next(line.next)}` : ""}</>;
  }
  if (line.kind === "live") {
    /* What is going, then what needs you (the cards: the rail's number), then the runs held with no card to say so. Each is said only when there is one. */
    const parts = [
      line.working ? <b className="font-semibold text-fg">{HEAD.working(line.working)}</b> : null,
      line.needs ? <b className="font-bold text-signal">{HEAD.needYou(line.needs)}</b> : null,
      line.held ? <b className="font-bold text-signal">{HEAD.held(line.held)}</b> : null,
    ].filter(Boolean);
    return <>{parts.map((part, i) => <span key={i}>{i ? " · " : ""}{part}</span>)}</>;
  }
  if (line.kind === "recorded") return <><b className="font-semibold text-fg">{HEAD.replay}</b> · <Shown text={line.title} /></>;
  return <>{HEAD.replaying} {line.at} · <b className="font-semibold text-fg">{HEAD.working(line.working)}</b>{line.asked ? <> · <b className="font-bold text-signal">{HEAD.asked(line.asked)}</b></> : null}</>;
}

function Glyph({ id }: { id: string }) {
  const g: Record<string, ReactNode> = {
    tool: <circle cx={13} cy={8} r={4.5} style={{ fill: "var(--c1)" }} />,
    model: <rect x={9} y={4} width={8} height={8} transform="rotate(45 13 8)" style={{ fill: "var(--c2)" }} />,
    marks: <><rect x={3} y={2} width={5} height={12} rx={1} className="fill-here" /><rect x={10.5} y={2} width={5} height={12} rx={1} className="fill-signal-solid" /><rect x={18} y={1} width={6} height={14} rx={1} className="fill-stop" /></>,
    lan: <rect x={6} y={1} width={14} height={14} rx={3} strokeWidth={1} className="stroke-fg" style={{ fill: "url(#oa-hatch)" }} />,
    rooms: <><circle cx={5} cy={8} r={3.5} className="fill-brand" /><circle cx={13} cy={8} r={3.5} fill="none" strokeWidth={1.4} className="stroke-here" /><circle cx={21} cy={8} r={3.5} fill="none" strokeWidth={1.4} strokeDasharray="2 2" className="stroke-fg-dimmer" /></>,
    reader: <rect x={1} y={3} width={24} height={10} rx={5} fill="none" strokeWidth={1.4} strokeDasharray="3 2" className="stroke-brand" />,
    clock: <><circle cx={8} cy={8} r={5} fill="none" strokeWidth={1.4} className="stroke-fg-dim" /><path d="M8 5v3l2 1.4" fill="none" strokeWidth={1.4} className="stroke-fg-dim" /></>,
    strip: <><rect x={1} y={5} width={16} height={7} rx={2} strokeWidth={1} className="fill-signal-soft stroke-signal-solid" /><rect x={21} y={1} width={2} height={14} className="fill-fg" /></>,
  };
  return <svg viewBox="0 0 26 16" aria-hidden="true" className="h-4 w-[26px] flex-none overflow-visible">{g[id]}</svg>;
}

export default function Header({ line, dot, list, onList, chip, replayBack, innerRef }: {
  line: Line; dot: "live" | "wait" | "past" | "quiet"; list: boolean; onList: () => void; chip: ReactNode; replayBack: ReactNode; innerRef?: Ref<HTMLElement>;
}) {
  const [help, setHelp] = useState(false);
  const legend = useRef<HTMLDivElement>(null);
  const { link } = useStream();
  const still = useReducedMotion();
  const paused = link.state !== "live" && link.state !== "connecting";
  /* THE LEGEND CLOSES ON ESCAPE, FIRST (a panel under it stays), and on a press anywhere outside it but the button that opens it. */
  useEffect(() => {
    if (!help) return;
    const away = (e: PointerEvent): void => { const at = e.target as Element; if (!legend.current?.contains(at) && !at.closest("[data-testid=help]")) setHelp(false); };
    const esc = (e: KeyboardEvent): void => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setHelp(false); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc, true);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc, true); };
  }, [help]);
  return (
    <header ref={innerRef} data-block="header" className="relative mb-3.5 flex min-h-[3.25rem] flex-wrap items-center gap-x-3 gap-y-2 max-nav:gap-x-2.5">
      <h1 className="m-0 text-greeting text-fg max-nav:text-[1.625rem]">{PAGE.title}</h1>
      <span data-testid="live-dot" data-dot={dot} aria-hidden="true"
        className={`size-[9px] flex-none rounded-full ${dot === "live" ? `bg-live ${still ? "" : "working-pulse"}` : dot === "wait" ? `bg-signal-solid ${still ? "" : "working-pulse"}` : dot === "past" ? "bg-transparent shadow-[inset_0_0_0_2px_var(--fg-dimmer)]" : "bg-fg-dimmer"}`} />
      <p className={`m-0 min-w-0 ${TEXT} order-last basis-full min-[1180px]:order-none min-[1180px]:basis-auto max-nav:order-3`} aria-live="polite" data-testid="status"><Sentence line={line} />{paused ? <span className="ml-2 text-fg-dimmer" title={link.reason ?? undefined}>· {HEAD.paused}</span> : null}</p>
      <div className="ml-auto flex min-w-0 flex-1 items-center justify-end gap-2 max-nav:order-4 max-nav:ml-0 max-nav:w-full">
        {replayBack}
        {chip}
        <button type="button" onClick={onList} aria-pressed={list} aria-label={list ? PAGE.mapLabel : PAGE.listLabel} data-testid="list-toggle"
          className="inline-flex h-[30px] flex-none cursor-pointer items-center gap-1.5 rounded-pill border border-line bg-surface px-2.5 text-meta font-semibold text-fg max-nav:absolute max-nav:right-9 max-nav:top-1.5"><Icon name="list" size={13} /><span className="nav:max-[1179px]:sr-only">{list ? PAGE.map : PAGE.list}</span></button>
        <button type="button" onClick={() => setHelp((v) => !v)} aria-label={HEAD.help} aria-expanded={help} aria-controls="oa-legend" data-testid="help"
          className="grid size-[30px] flex-none cursor-pointer place-items-center rounded-pill border border-line bg-surface p-0 text-meta font-semibold text-fg max-nav:absolute max-nav:right-0 max-nav:top-1.5">?</button>
      </div>
      {help ? (
        <div ref={legend} id="oa-legend" role="dialog" aria-label={HEAD.help} className="absolute right-0 top-[calc(100%+6px)] z-30 w-[min(340px,calc(100vw-2rem))] rounded-m border border-line bg-surface p-3 text-meta text-fg-dim shadow-2">
          <h3 className="m-0 mb-2 text-meta font-semibold text-fg">{HEAD.help}</h3>
          <ul className="m-0 grid list-none gap-1.5 p-0">{LEGEND.map((l) => <li key={l.id} className="flex items-center gap-2.5 leading-snug"><Glyph id={l.id} />{l.words}</li>)}</ul>
        </div>
      ) : null}
    </header>
  );
}
