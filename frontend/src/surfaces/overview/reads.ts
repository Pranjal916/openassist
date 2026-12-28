/* What the Overview reads: one route, `GET /overview/live`, read again when the stream says the runs, the events, the cards or the live calls moved (never on a timer).
 * `live` is the revision the bus moves when a run starts, ends, changes the kind of its newest frame or enters a tool call: a call's span is written when it ENDS, so without it a call
 * under way would not show until it landed.
 *
 * THE CURSOR IS THE PAGE'S, not the server's: the first read takes the hour, every later one passes back the `cursor` of the last as `since` and gets only what is new. A call's crossings and
 * its key are written after the call, so a span read once can be incomplete: once a quiet `SETTLE_MS` has gone by after a change in the calls or in the rooms, the page reads the hour whole
 * again and the spans it holds are the server's. `spans` is everything held, oldest first: the hour, and at most the `span_cap` the server says. */
import { useEffect, useMemo, useRef, useState } from "react";

import type { OverviewLive, OverviewSpan } from "../../contract/wire";
import type { Approval } from "../../kernel/lib/approvaltypes";
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import { mergeSpans } from "./model";
import { SETTLE_MS } from "./scale";

type OverviewState = { read: Resource<OverviewLive>; snapshot: OverviewLive | null; spans: OverviewSpan[]; receivedAt: number };

const path = (since: number | null): string => (since === null ? "/overview/live" : `/overview/live?since=${since}`);

export function useOverviewLive(): OverviewState {
  const runsRev = useRevision("runs");
  const eventsRev = useRevision("events");
  const approvalsRev = useRevision("approvals");
  const liveRev = useRevision("live");
  const [settle, setSettle] = useState(0);
  const cursor = useRef<number | null>(null);
  const read = useResource<OverviewLive>(() => api<OverviewLive>(path(cursor.current)), [runsRev, eventsRev, approvalsRev, liveRev, settle]);
  const [held, setHeld] = useState<{ snapshot: OverviewLive | null; spans: OverviewSpan[]; receivedAt: number }>({ snapshot: null, spans: [], receivedAt: 0 });

  useEffect(() => {
    const got = read.data;
    if (!got) return;
    cursor.current = got.cursor;
    setHeld((prev) => ({
      snapshot: got, receivedAt: Date.now(),
      spans: mergeSpans(got.since === null ? [] : prev.spans, got.spans, got.now, got.window_ms, got.span_cap),
    }));
  }, [read.data]);

  /* WHAT THE SETTLE READ WAITS ON: the calls the page holds (the newest event's id) and which rooms are up and busy. A read that changes neither (the settle read itself) does not start another. */
  const moved = useMemo(() => {
    const got = held.snapshot;
    return got ? `${got.cursor}|${got.plugins.map((p) => `${p.name}:${Number(p.live)}${Number(p.busy)}`).join(",")}` : null;
  }, [held.snapshot]);
  const first = useRef<string | null>(null);
  useEffect(() => {
    if (moved === null) return;
    if (first.current === null) { first.current = moved; return; }
    const timer = setTimeout(() => { cursor.current = null; setSettle((n) => n + 1); }, SETTLE_MS);
    return () => clearTimeout(timer);
  }, [moved]);

  return { read, ...held };
}

/** One run's own spans, and its readers' and sub-agents', whatever their age (a replay). `null` while no run is asked for. */
export function useTrace(id: string | null): Resource<OverviewLive | null> {
  const runsRev = useRevision("runs");
  const eventsRev = useRevision("events");
  return useResource<OverviewLive | null>(() => (id ? api<OverviewLive>(`/overview/live?trace=${encodeURIComponent(id)}`) : Promise.resolve(null)), [id, runsRev, eventsRev]);
}

/** The cards waiting, in full, for the chip and the panel: the one read besides `/overview/live`, and it is there on purpose. A held call is a real approval row, and the exact action it asks for
 *  (`exactAction`, the words the owner taps Allow on) is that row's, not the overview's: `/overview/live` carries only the few fields a strip draws (`needs`). So the card is read the way the
 *  Approvals queue reads it, rather than copied into the overview's route and left to drift from the card the owner answers. Nothing is asked while none waits. */
export function usePendingCards(waiting: number): Resource<Approval[] | null> {
  const approvalsRev = useRevision("approvals");
  return useResource<Approval[] | null>(() => (waiting ? api<Approval[]>("/approvals?state=pending") : Promise.resolve(null)), [waiting, approvalsRev]);
}
