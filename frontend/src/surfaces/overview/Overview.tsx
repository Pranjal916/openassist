/* OVERVIEW: the machine at work, drawn from the real spans of the last hour and nothing else. Four things on screen: a header line (what is going on, in one sentence, with the chip when
 * something waits on you), the map (runs, the Sentinel wall, rooms, the Smokescreen wall, hosts, Keys), one thin timeline, and, when it is quiet, one Today line in the chip's place.
 * Everything else opens on a press, in one panel.
 *
 * Today is personal (the calendar, the mail, what waits on you). This page is the other half: what the assistant did on your behalf and what it was allowed to reach.
 * It reads one route, again when the stream says something moved, and its clock only counts what is already on screen. A press on a mark only opens it; the timeline alone moves the playhead,
 * and an answer to a held call, made from anywhere, puts the page back on now. */
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import type { OverviewLive } from "../../contract/wire";
import { useHolds } from "../../kernel/lib/decidehold";
import { useNeedsYou } from "../../kernel/lib/needsyou";
import { useNarrow } from "../../kernel/lib/useNarrow";
import { clockSeconds } from "../../kernel/ui/clock";
import { Failed, Skeleton } from "../../kernel/ui/State";
import Header, { type Line } from "./Header";
import { buildMap } from "./map/build";
import FlowMap from "./map/Map";
import MapStack from "./map/Stack";
import { assignColours, callsOf, decisionsOf, markKind, markTime, roomOfPlugin, spanKey, EDGE_ROOM, BUILTIN_ROOM, type Room } from "./model";
import { useReducedMotion } from "./motion";
import { useBottomOf, useRoomFor } from "./viewport";
import NeedsChip from "./NeedsChip";
import { describe } from "./panel/describe";
import Panel from "./panel/Panel";
import { usePendingCards, useOverviewLive, useTrace } from "./reads";
import type { Sel } from "./sel";
import { SpanList } from "./SpanList";
import TodayLine from "./TodayLine";
import type { Tone } from "./timeline/marks";
import { stripOf } from "./strip";
import Timeline from "./timeline/Timeline";
import { PANEL_PX } from "./scale";
import { MARK_WORD, PAGE, REPLAY, TL, runName, spanTitle } from "./words";

/** A clock for what is already on screen (a wait's age, the line for now). `setTimeout` and not an interval: it is one tick at a time, only while something is going, and it reads nothing. */
function useClock(active: boolean): number {
  const [at, setAt] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    let timer: ReturnType<typeof setTimeout>;
    const tick = (): void => { setAt(Date.now()); timer = setTimeout(tick, 1000); };
    timer = setTimeout(tick, 1000);
    return () => clearTimeout(timer);
  }, [active]);
  return at;
}

const TONE_OF = { allowed: "allowed", approved: "allowed", held: "held", denied: "denied", "sent-back": "neutral" } as const;

export default function Overview() {
  const live = useOverviewLive();
  const [params, setParams] = useSearchParams();
  const traceId = params.get("trace");
  const trace = useTrace(traceId);
  const reduced = useReducedMotion();
  const narrow = useNarrow();
  const [sel, setSel] = useState<Sel | null>(null);
  const [scrub, setScrub] = useState<number | null>(null);
  const [lanesOpen, setLanesOpen] = useState(false);
  const [roomsOpen, setRoomsOpen] = useState(false);
  const [list, setList] = useState(false);
  const snapshot = live.snapshot;
  const pending = usePendingCards(snapshot?.needs.length ?? 0);
  /* THE ONE NUMBER (`lib/needsyou`): the rail's badge, the tray's pill and this header say the same figure (never fewer than the held calls the chip draws, if the shell's reads are a moment behind); the chip says where the rest are. */
  const shared = useNeedsYou();
  /* A card in its hold for Undo is answered as far as the owner can tell: every count here leaves it at the tap, and takes it back if Undo does. */
  const holds = useHolds();
  const head = useRef<HTMLElement>(null);

  const busy = !!snapshot && (snapshot.runs.some((r) => r.live) || snapshot.needs.length > 0 || snapshot.flying.length > 0);
  const clock = useClock(busy);
  const colours = useRef<Map<string, number>>(new Map());

  /* WHICH READ THE PAGE DRAWS: the hour as it is, or one run's own record. A replay has no card waiting and no call under way: those are facts about now. */
  const recorded = traceId !== null && trace.data !== null ? trace.data : null;
  const read = useMemo<OverviewLive | null>(() => (recorded ? { ...recorded, needs: [], flying: [] } : snapshot), [recorded, snapshot]);
  const spans = recorded ? recorded.spans : live.spans;
  if (read) colours.current = assignColours(read.runs, colours.current);

  const now = read ? (recorded ? Math.max(0, ...recorded.spans.map((s) => s.ts), ...recorded.runs.map((r) => r.ended_ts ?? r.started_ts)) : read.now + Math.max(0, clock - live.receivedAt)) : clock;
  const at = scrub ?? now;
  const scrubbed = scrub !== null || recorded !== null;

  const model = useMemo(() => (read ? buildMap({ read, spans, at, scrubbed, colours: colours.current, roomsOpen, recorded: recorded !== null }) : null),
    [read, spans, at, scrubbed, roomsOpen, recorded]);

  const rooms: Room[] = useMemo(() => {
    if (!read || !model) return [];
    const all = [...model.rows.map((r) => r.room), ...model.rows.flatMap((r) => r.room.members ?? []), ...read.plugins.map(roomOfPlugin), EDGE_ROOM, BUILTIN_ROOM];
    return [...new Map(all.map((r) => [r.key, r])).values()];
  }, [read, model]);

  /* WHAT NEEDS YOU: the one number the rail and the chip say (never fewer than the held calls this read names), in the header, the chip and the Sentinel's panel alike. */
  const open = read ? read.needs.filter((n) => !holds.some((h) => h.id === n.id)).length : 0;
  const waiting = recorded ? 0 : Math.max(shared ?? 0, open);

  const goLive = (): void => { setScrub(null); if (traceId) setParams({}, { replace: true }); };
  const replay = (id: string): void => { setScrub(null); setSel(null); setParams({ trace: id }); };
  const described = read && sel ? describe(sel, { read, spans, at, scrubbed, now, colours: colours.current, rooms, go: setSel, replay: recorded ? null : replay, cards: pending.data ?? [], waiting }) : null;
  useEffect(() => { if (sel && read && !described) setSel(null); }, [sel, read, described]);

  const blank = !read || !model || (traceId !== null && !recorded) || (recorded !== null && recorded.runs.length === 0);
  const headBottom = useBottomOf(head, 100, !blank);
  /* THE PANEL TAKES ITS ROOM: on a desktop the page stands back from it, so a press never lies under what it opened. */
  const root = useRef<HTMLDivElement>(null);
  const room = useRoomFor(root, PANEL_PX, described !== null && !narrow);
  if (blank) {
    return (
      <div ref={root} className="grow shrink-0" data-testid="overview">
        <h1 className="m-0 mb-3.5 text-greeting text-fg max-nav:text-[1.625rem]">{PAGE.title}</h1>
        {traceId && trace.error ? <Failed error={trace.error} retry={trace.reload} read={REPLAY.failed} />
          : recorded ? <p className="m-0 text-body text-fg-dim">{REPLAY.missing} <button type="button" onClick={goLive} className="cursor-pointer border-0 bg-transparent p-0 font-[inherit] text-brand underline">{TL.back}</button></p>
          : live.read.error ? <Failed error={live.read.error} retry={live.read.reload} read={PAGE.failed} /> : <Skeleton lines={4} shape="row" />}
      </div>
    );
  }

  /* THE STRIP: the runs of the stretch the axis covers, from the read as it is at its newest, whatever the playhead says. */
  const strip = stripOf(read, spans, colours.current, now, recorded !== null);
  const { axis, earlier } = strip;
  const decisions = decisionsOf(read.decided);
  const earlierMarks = axis.compressed ? callsOf(read.wall_marks.sentinel).filter((c) => markTime(c.span) < axis.start).map((c) => {
    const kind = markKind(c, decisions);
    return { id: `e${c.span.id}`, t: markTime(c.span), tone: TONE_OF[kind] as Tone, sel: { k: "span", key: spanKey(c.span) } as Sel, label: `${spanTitle(c.span)} · ${MARK_WORD[kind]}` };
  }) : [];

  const past = scrubbed;
  const traceRun = recorded?.runs.find((r) => r.trace_id === traceId);
  const line: Line = recorded ? { kind: "recorded", title: traceRun ? runName(traceRun) : "" }
    : past ? { kind: "past", at: clockSeconds(at), working: model.working, asked: model.asked }
    : model.working === 0 && waiting === 0 && model.held === 0 ? { kind: "quiet", lastRun: read.facts.last_run_ts, next: read.next_job?.at ?? null }
    : { kind: "live", working: model.working, needs: waiting, held: model.held };
  const dot = past ? "past" : waiting || model.held ? "wait" : model.working ? "live" : "quiet";
  const toggle = (open: boolean, set: (v: boolean) => void): (() => void) => () => set(!open);

  return (
    <div ref={root} className="grow shrink-0" data-testid="overview">
      <Header innerRef={head} line={line} dot={dot} list={list} onList={() => setList((v) => !v)}
        replayBack={recorded ? <button type="button" onClick={goLive} data-testid="leave-replay" className="inline-flex h-[30px] flex-none cursor-pointer items-center rounded-pill border border-line bg-surface px-2.5 text-meta font-semibold text-fg">{TL.back}</button> : null}
        chip={<NeedsChip needs={snapshot?.needs ?? []} cards={pending} plugins={snapshot?.plugins ?? []} now={now} onTap={goLive} elsewhere={Math.max(0, waiting - (snapshot?.needs.filter((n) => !holds.some((h) => h.id === n.id)).length ?? 0))} />} />
      {/* Under the header, which the panel never covers: this is what stands back from it. */}
      <div className="transition-[padding-right] duration-200" style={room ? { paddingRight: room } : undefined} data-testid="overview-body">
      {live.read.error ? <div className="mb-3"><Failed error={live.read.error} retry={live.read.reload} read={PAGE.failed} /></div> : null}
      {recorded?.tree_partial ? <p className="m-0 mb-3 text-meta text-fg-dimmer">{REPLAY.cut}</p> : null}
      {list ? (
        <SpanList spans={spans} read={read} />
      ) : (
        <section aria-label="Call flow and timeline" className="overflow-hidden rounded-card bg-surface shadow-rest">
          <div data-block="map">{narrow ? <MapStack model={model} sel={sel} select={setSel} toggleRooms={toggle(roomsOpen, setRoomsOpen)} /> : <FlowMap model={model} read={read} sel={sel} select={setSel} toggleRooms={toggle(roomsOpen, setRoomsOpen)} reduced={reduced} docked={room > 0} />}</div>
          {model.quiet && !past && read.needs.length === 0 ? <TodayLine read={read} open={() => setSel({ k: "report" })} /> : null}
          <Timeline read={read} spans={spans} views={strip.views} axis={axis} cut={now} scrub={scrub} setScrub={setScrub} recorded={recorded !== null}
            sel={sel} select={setSel} open={lanesOpen} toggleOpen={toggle(lanesOpen, setLanesOpen)} narrow={narrow} reduced={reduced} earlier={earlier} earlierMarks={earlierMarks} openEarlier={() => setSel({ k: "earlier" })} />
        </section>
      )}
      </div>
      <Panel described={described} onClose={() => setSel(null)} top={headBottom + 8} />
    </div>
  );
}
