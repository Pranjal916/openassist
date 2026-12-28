/* The strip as the page draws it, from the read at its newest: which runs are lanes, the axis they sit on, and the runs of the day that are not (`earlier`). One function, so the page and the
 * panel that opens from "earlier · n runs" say the same thing. The stretch widens to the oldest run going or ended in the last few minutes, so a quiet hour does not flatten the calls of the
 * minute; what is older is "earlier". */
import type { OverviewDayRun, OverviewLive, OverviewSpan } from "../../contract/wire";
import { runViews, type RunView } from "./model";
import { AXIS_RECENT_MS } from "./scale";
import { liveAxis, recordedAxis, type Axis } from "./timeline/axis";

export type Strip = {
  /** Every run held, going or ended, before the axis cuts it. */
  all: RunView[]; views: RunView[]; axis: Axis;
  /** How many runs began today and are not a lane, and which of them the read lists (its own cap may list fewer). */
  earlier: number; earlierRuns: OverviewDayRun[];
};

export function stripOf(read: OverviewLive, spans: readonly OverviewSpan[], colours: ReadonlyMap<string, number>, now: number, recorded: boolean): Strip {
  const all = runViews(read, colours, now, recorded, Infinity);
  /* The day's count is of runs begun since midnight, so only the lanes begun since midnight come off it: a run still going from last night is a lane and none of today's. */
  const ofToday = (vs: readonly RunView[]): number => vs.filter((v) => v.run.started_ts >= read.spend.since).length;
  const recent = all.filter((v) => recorded || v.run.ended_ts === null || v.run.ended_ts >= now - AXIS_RECENT_MS);
  const first = recent.length ? Math.min(...recent.map((v) => v.run.started_ts)) : null;
  const lastCall = Math.max(0, ...spans.map((s) => s.ts));
  const axis = recorded ? recordedAxis(first ?? now, Math.max(lastCall, now)) : liveAxis(now, read.window_ms, first, read.spend.since, read.facts.today.runs > ofToday(recent));
  const views = all.filter((v) => v.run.ended_ts === null || v.run.ended_ts >= axis.start);
  const drawn = new Set(views.map((v) => v.run.trace_id));
  return { all, views, axis, earlier: recorded ? 0 : Math.max(0, read.facts.today.runs - ofToday(views)), earlierRuns: recorded ? [] : read.facts.today_runs.filter((r) => !drawn.has(r.trace_id)) };
}
