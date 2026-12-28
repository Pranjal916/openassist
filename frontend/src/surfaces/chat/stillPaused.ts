/* A CONVERSATION WHOSE PAUSED RUN THE OWNER HAS ALREADY DENIED. The card was denied and the process that runs turns could not be reached, so the run is still paused (`GET /approvals?state=paused`,
 * the cards the Approvals page lists under Still paused): the stored pause row still says `needs_approval`, and read alone it tells the owner to approve what they refused. This reads the
 * server's own list, only while the conversation is paused, and says which traces are in that state, so the header, the thread's pause sentence and the box's foot say what is true. */
import { createContext, useEffect, useMemo, useReducer } from "react";

import { api } from "../../kernel/lib/api";
import type { Approval } from "../../kernel/lib/approvaltypes";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { subscribeDecisions } from "../../kernel/shell/decisionRecords";

/** The traces of this conversation that are denied and still paused, for the thread to read without a prop of its own. */
export const StillPausedTraces = createContext<ReadonlySet<string>>(new Set());

export function useStillPaused(paused: boolean, session: string | null | undefined): ReadonlySet<string> {
  const moved = useRevision("approvals");
  /* A tap in this tab says so at once (`remember`), before the stream has moved. */
  const [tick, again] = useReducer((n: number) => n + 1, 0);
  useEffect(() => subscribeDecisions(again), []);
  const read = useResource<Approval[]>(() => (paused ? api<Approval[]>("/approvals?state=paused") : Promise.resolve([])), [paused, moved, tick]);
  const rows = read.data;
  return useMemo(() => new Set((Array.isArray(rows) ? rows : [])
    .filter((row) => paused && session && row.session_id === session && row.trace_id).map((row) => row.trace_id as string)), [rows, paused, session]);
}
