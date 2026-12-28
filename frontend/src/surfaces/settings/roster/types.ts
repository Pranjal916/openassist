/* The Agents read, as `GET /agents` answers it. Declared here rather than in the shared wire
 * file, as Activity and Tasks do for their own reads: the screen is the only reader. A field
 * the server could not source arrives as null and is drawn as a dash, never as a default. */
import type { Price } from "../../../contract/wire";

export type Reaches = { network: string | null; files: string | null; door: string | null };

export type LastRun = {
  ts: number | null; status: string; what: string | null; reason: string | null;
};

export type Principal = {
  name: string; title: string; role: string; never: string;
  kind: string; tier: string; runs_in: string; box: string | null; job: string | null;
  reaches: Reaches; route: string; scope: string | null; lane: string | null; thinks: boolean;
  taint: string | null; state: "idle" | "working"; last_run: LastRun | null;
  tokens_today: number | null; cost_today: number | null;
  /** What `cost_today` may say (`core/cost/pricestate.py`); null with it. */
  price_today?: Price | null;
  /** The critic's stored verdicts asked today, summed by the read; on the reviewer alone. */
  verdicts?: { concur: number; challenge: number };
};

export type Chain = { checked_ms: number; breaks: string[]; alert: string } | null;

export type Roster = {
  count: number; principals: Principal[]; tiers: Record<string, string>;
  door: { routes: string[]; decisions_today: number | null; chain: Chain };
};

/** `GET /runs`: the newest page of runs and every state's count; `waiting` is what is held. */
export type RunsRead = {
  items: { trace_id: string; task?: string; raw_prompt?: string; job?: string | null;
           started_ts?: number | null; status?: string }[];
  states?: Record<string, number>;
};

/** `GET /schedule`: only the occurrence history is read here. */
export type ScheduleRead = {
  history?: { id: number; job: string; started_ts?: number | null;
              scheduled_for?: number; status?: string }[];
};

/** One finding as `GET /analyst/findings` serves it: the design record's closed schema, plus the rule's id
 *  and what became of the page a critical earned. `source` is `A` for a rule and `B` for the model. */
export type Finding = {
  id: number; rule: string; what: string; evidence: string[]; tier: Tier;
  suggested_action: string; source: "A" | "B"; page: string | null;
};

export type Tier = "critical" | "warning" | "note";

/** `phase_b` is `ok` or `unavailable: <why>` (Phase A only ran); `model` and `box_kind` are what was asked. */
export type AnalystRun = {
  id: number; started_ms: number; finished_ms: number | null; rows_read: Record<string, number>;
  pages_sent: number; error: string | null; model: string | null; box_kind: string | null;
  phase_b: string | null; b_kept: number; b_lowered: number;
};

/** The weekly check, from `GET /analyst/status`: `none` before its first run, `passing` when every planted fault was caught,
 *  `failing` when one was missed (`missed` names the rules that did not catch theirs). */
export type AnalystControls = {
  state: "none" | "passing" | "failing"; when: number | null; seeded: number; caught: number; of: number;
  missed: string[]; duration_ms: number | null;
};

/** `none`: never run. `running`: the scheduler holds an occurrence. `done` / `failed`: the newest run. */
export type AnalystRead = {
  state: "none" | "running" | "done" | "failed"; run: AnalystRun | null; findings: Finding[];
  counts: Record<Tier | "model_only", number>; failure: string | null; heartbeat_ms: number | null;
};
