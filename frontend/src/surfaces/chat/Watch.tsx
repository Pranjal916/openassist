/* WHICH TURNS STARTED BACKGROUND TASKS, read off what the thread already holds — the `subagent` frames a live turn collected
 * (`chatframes.ts`), or the `spawn` calls in a turn's own steps or its reloaded `work` — so deciding costs no request. The block
 * that draws them is `Kids.tsx`.
 */
import type { SpanFrame, SubagentFrame, TraceStep } from "../../contract/wire";

/** The tool a turn starts a background task with (`core/agent/specs.py`). */
export const SPAWN = "spawn";

/** How many background tasks a turn started, from whatever the thread has for it: the live
 *  frames, the turn's own steps, or a reloaded row's `work`. Calls are counted by span, since
 *  a spawn held on a card is recorded twice under one. */
export function spawnedBy({ frames, steps, work }: {
  frames?: SubagentFrame[]; steps?: TraceStep[]; work?: SpanFrame[];
}): number {
  const spans = new Set<string>();
  for (const row of [...(steps || []), ...(work || [])] as { kind?: string; tool?: string;
                                                            span_id?: string }[]) {
    if (row.kind === "tool_call" && row.tool === SPAWN) spans.add(row.span_id || "");
  }
  return Math.max(frames?.length || 0, spans.size);
}
