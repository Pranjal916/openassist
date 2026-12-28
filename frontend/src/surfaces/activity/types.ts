/* The reads Activity's tabs draw, as far as they use them. Types only. */

/** `GET /analyst/findings`: a finding is the design record's closed schema plus the rule that filed it and what became of the page a
 *  critical earned (`sent`, `unset`, `capped`, `repeat`, `failed: …`); `source` is `A` for a rule and `B` for the model. */
export type Finding = {
  id: number; rule: string; what: string; evidence: string[]; tier: "critical" | "warning" | "note" | (string & {});
  suggested_action: string; source: "A" | "B" | (string & {}); page: string | null;
};
export type AnalystRun = {
  id: number; started_ms: number; finished_ms: number | null; rows_read: Record<string, number>; pages_sent: number;
  error: string | null; model: string | null; box_kind: string | null; phase_b: string | null; b_kept: number; b_lowered: number;
};
export type AnalystRead = {
  state: "none" | "running" | "done" | "failed" | (string & {}); run: AnalystRun | null; findings: Finding[];
  counts: Record<string, number>; failure: string | null; heartbeat_ms: number | null;
};

/** `GET /approvals/grants`: one standing grant. `scope` is `run`, `chat` (a private mark allowed in a chat) or `task`; `until` is unix ms. */
export type Grant = { id: string; what: string; scope: string; granted_at: number; until: number; given_by: string | null; last_used: number | null; approval_id?: number | null };
