/* The Grounds' one read: every open run, where it is, what is waiting, and the rooms. All of it existing routes (the same ones the tray and
 * the Plugins page read), refreshed on the stream's revisions and never on a timer, so a quiet system costs no requests at all.
 *
 * A burst of revisions while a run works is one read at a time: a change during a read asks for one more after it, and reads sit at least
 * `GAP_MS` apart. A run that was open and has gone is asked about once, so its figure can finish the way the run did. */
import { useEffect, useMemo, useRef, useState } from "react";

import type { Approval, LanEntry, TraceStep } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useNeedsYou } from "../../kernel/lib/needsyou";
import { useRevision } from "../../kernel/lib/stream";
import { openRows, type Occurrence, type Row, type RunRow, type Tree } from "../../kernel/lib/trayitems";
import { homeOf, whereOf, type Spot } from "./where";

/** What `GET /plugins` serves that the Grounds draws. */
export type Plugin = {
  name: string; title?: string | null; state?: string; sentinel?: string; calls_today?: number; last_call_ms?: number | null;
  waiting?: number; tier?: string;
  /** What its sandbox reaches, read through `reachOf` as How it works and the plugin's Access card read it: public hosts and hosts of your own network. */
  hosts?: string[]; lan?: LanEntry[];
};
export type Figure = Row & { spot: Spot; card?: Approval; ending?: "done" | "failed" };
export type Grounds = { figures: Figure[]; plugins: Plugin[]; waiting: number; lastEnded: number | null; extra: number };

const GAP_MS = 900;
/** The figures followed at once; past this they are counted, not drawn, and the list holds them all. */
const MOST = 24;
/** How long a finished figure stays to end its walk. */
const ENDING_MS = 2600;

type Runs = { items: (RunRow & { ended_ts?: number | null })[] };

async function read(): Promise<{ rows: Figure[]; plugins: Plugin[]; waiting: number; lastEnded: number | null; extra: number }> {
  const [waiting, running, recent, schedule, cards, plugins] = await Promise.all([
    api<Runs>("/runs?state=waiting"), api<Runs>("/runs?state=running"), api<Runs>("/runs?limit=1"),
    api<{ history?: Occurrence[] }>("/schedule"), api<Approval[]>("/approvals"), api<Plugin[]>("/plugins"),
  ]);
  const held = (Array.isArray(cards) ? cards : []).filter((card) => card.actionable !== false);
  const history = schedule.history ?? [];
  const asked = [...waiting.items, ...running.items].filter((run) => !run.job).slice(0, MOST);
  const trees = new Map<string, Tree>();
  await Promise.all(asked.map((run) => api<Tree>(`/runs/${encodeURIComponent(run.trace_id)}/subagents`)
    .then((tree) => { trees.set(run.trace_id, tree); }, () => undefined)));
  const open = openRows(waiting.items, running.items, trees, history, new Set(held.map((a) => a.trace_id).filter((t): t is string => !!t)));
  const followed = open.slice(0, MOST);
  const rooms = (Array.isArray(plugins) ? plugins : []).filter((p) => p.state === "installed").map((p) => ({ name: p.name, title: p.title }));
  const steps = new Map<string, TraceStep[]>();
  await Promise.all(followed.filter((row) => row.trace).map((row) => api<{ steps?: TraceStep[] }>(`/runs/${encodeURIComponent(row.trace as string)}/trace`)
    .then((found) => { steps.set(row.trace as string, found.steps ?? []); }, () => undefined)));
  const rows = followed.map((row): Figure => {
    const card = held.find((a) => a.trace_id === row.trace);
    return { ...row, card, spot: whereOf(row, steps.get(row.trace ?? "") ?? [], card, rooms) };
  });
  return {
    rows, plugins: Array.isArray(plugins) ? plugins : [], waiting: held.length, extra: open.length - followed.length,
    lastEnded: recent.items[0]?.ended_ts ?? null,
  };
}

export function useGrounds(): { data: Grounds | null; error: string | null; retry: () => void } {
  const revisions = [useRevision("runs"), useRevision("events"), useRevision("approvals"), useRevision("schedule")].join("|");
  const [data, setData] = useState<Grounds | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nudge, setNudge] = useState(0);
  const flight = useRef({ busy: false, again: false, at: 0 });
  const open = useRef(new Map<string, Figure>());
  const ending = useRef(new Map<string, Figure>());
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    const state = flight.current;
    const publish = (found: Awaited<ReturnType<typeof read>>) => {
      setData({ figures: [...found.rows, ...ending.current.values()], plugins: found.plugins, waiting: found.waiting, lastEnded: found.lastEnded, extra: found.extra });
    };
    const finish = async (found: Awaited<ReturnType<typeof read>>) => {
      const ids = new Set(found.rows.map((row) => row.id));
      const gone = [...open.current.values()].filter((row) => !ids.has(row.id) && !ending.current.has(row.id));
      open.current = new Map(found.rows.map((row) => [row.id, row]));
      await Promise.all(gone.map(async (row) => {
        const run = row.trace ? await api<{ status?: string }>(`/runs/${encodeURIComponent(row.trace)}`).catch(() => null) : null;
        const ok = !!run?.status?.startsWith("ok");
        ending.current.set(row.id, {
          ...row, ending: ok ? "done" : "failed",
          spot: ok ? { place: homeOf(row), doing: "Finished", tone: "run" } : { ...row.spot, doing: `Stopped: ${run?.status ?? "it ended"}`, tone: "stop" },
        });
        window.setTimeout(() => {
          ending.current.delete(row.id);
          if (alive.current) setData((was) => (was ? { ...was, figures: was.figures.filter((f) => f.id !== row.id || !f.ending) } : was));
        }, ENDING_MS);
      }));
    };
    const run = () => {
      if (state.busy) { state.again = true; return; }
      const wait = Math.max(0, state.at + GAP_MS - Date.now());
      state.busy = true;
      window.setTimeout(() => {
        state.at = Date.now();
        read().then(async (found) => {
          await finish(found);
          if (!alive.current) return;
          publish(found);
          setError(null);
        }).catch((caught: unknown) => {
          if (alive.current) setError(caught instanceof Error ? caught.message : String(caught));
        }).finally(() => {
          state.busy = false;
          if (state.again && alive.current) { state.again = false; run(); }
        });
      }, wait);
    };
    run();
    return () => { alive.current = false; };
  }, [revisions, nudge]);

  /* "WAITING FOR YOU" IS THE SHELL'S ONE NUMBER (`lib/needsyou`) once it has answered, so the Map says what the rail's badge says; the cards counted here are the read's own until then. */
  const needs = useNeedsYou();
  const said = useMemo(() => (data && needs !== undefined ? { ...data, waiting: needs } : data), [data, needs]);
  return { data: said, error, retry: () => setNudge((n) => n + 1) };
}
