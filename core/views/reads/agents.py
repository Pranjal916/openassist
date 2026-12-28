"""The Agents screen's read: the principals around the one door, composed from what exists.

Nothing here opens a transaction or writes a row, and nothing is configured here: policy comes
in as an argument (`config/policy.json`, read, never written), the rest is `job_runs`, `runs`
and `events`, and the two facts about the gate (decisions today, the last chain check) are handed
in by the route that owns their readers.

A PRINCIPAL IS ON THE SCREEN ONLY WHEN A SOURCE NAMES IT (`PRINCIPALS[...]["named_by"]`): the
session (always, it is the chat agent), a job the policy schedules, the critic's purpose in the
meter, the sentinel in the services map. The analyst is the job `analyst`, so it has a card when
the policy mints it; a role with no code is not in the table.
A FIELD NO SOURCE CARRIES IS `None`, never a guess: the screen draws the dash.

TIER FOLLOWS FROM KIND. `TIERS` is the page's legend; `TIER_OF_KIND` is the one table that
maps a principal's kind to a row of it, so a principal never states its own tier.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from core.cost import pricestate
from core.inference import resolve as resolve_mod
from core.config.roles import LOCAL_PROVIDER_SLUG
from core.runs.states import run_state
from core.security import metered as metered_mod

#: The tier legend. Served with the roster so the screen holds no copy.
TIERS: dict[str, str] = {
    "T0": "you", "T1": "trusted code", "T2": "scheduled principal", "T3": "your turn",
    "T3'": "a child task", "T5": "a reviewer",
}
#: A principal's kind, to its tier. `owner` (T0) and `child` (T3') are legend rows with no card. A tier keeps its name when
#: the kind it stood for goes, so T4 is not reused.
TIER_OF_KIND: dict[str, str] = {
    "owner": "T0", "code": "T1", "job": "T2", "turn": "T3", "child": "T3'",
    "reviewer": "T5",
}
_NO_MODEL = "no model"
#: The routes in: `POST /approvals` is the owner's own and is always there.
DOOR_ROUTES = ("POST /approvals",)


def _jobs(policy: dict) -> dict:
    return policy.get("jobs") or {}


#: The roster. `named_by` says which source puts the principal on the screen; `job` the policy
#: job whose runs are its runs; `thinks` whether it holds a model at all.
PRINCIPALS: dict[str, dict] = {
    "session": {
        "title": "Chat", "kind": "turn", "thinks": True,
        "role": "Talks with you, plans, calls tools, may spawn a child task.",
        "never": "leave this machine without a card", "runs_in": "the agent",
        "reach": ("none", "/workspace rw", "chat · cards"),
        "named_by": lambda p: True},
    "curator": {
        "title": "Memory tidy-up", "kind": "job", "job": "curate", "thinks": True,
        "role": "Turns the day's notes into memory, nightly and on your tap.",
        "never": "save outside text as a fact without asking", "runs_in": "the console, nightly",
        "reach": ("none", "memory ro · its day note rw", "chat"),
        "named_by": lambda p: "curate" in _jobs(p)},
    "scheduler": {
        "title": "Scheduler", "kind": "code", "thinks": False, "clock": True,
        "role": "The clock: runs jobs in their windows, retries, records every run.",
        "never": "run a job outside its window", "runs_in": "the console",
        "reach": ("none", "runs table", "starts jobs"),
        "named_by": lambda p: bool(_jobs(p))},
    "analyst": {
        "title": "Nightly check", "kind": "job", "job": "analyst", "thinks": True,
        "role": "Reads every log nightly, flags anomalies, proposes; never acts.",
        "never": "lower a tier · write memory · send", "runs_in": "the console, nightly",
        "reach": ("none", "audit chain · vault trail · run logs, read-only", None),
        "outbound": "ntfy_post",
        "named_by": lambda p: "analyst" in _jobs(p)},
    "critic": {
        "title": "Critic", "kind": "reviewer", "thinks": True, "purpose": "critic",
        "role": "Judges one action against its rule: concur or challenge, never approve.",
        "scope": "task · tool · rule · digest",
        "never": "approve or deny", "runs_in": "the console's model lane",
        "reach": ("none", "none", "none"), "route": "verdict",
        "named_by": lambda p: "critic" in metered_mod.PURPOSES},
    "sentinel": {
        "title": "Sentinel", "kind": "code", "thinks": False,
        "role": "Deterministic policy, no model: decides every call and logs every crossing.",
        "never": "be talked to", "runs_in": "the console",
        "reach": ("the edge", "policy ro · audit chain", "is the door"),
        "named_by": lambda p: "sentinel" in (p.get("services") or {})},
}


def day_start_ms(now_ms: int) -> int:
    """Midnight UTC of the day `now_ms` falls in: the ledger's own day (`month_start_ms`
    in `core/views/eval/ledger.py` counts in UTC), so a figure here and on Activity share a clock."""
    now = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc)
    return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def day_iso(now_ms: int) -> str:
    return datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def _reaches(spec: dict, policy: dict) -> dict:
    """Files and door are the page's labels; the network reach is read from policy where policy
    names it (a tool's host). The page's own word stands only for a principal policy says nothing about."""
    label, files, door = spec["reach"]
    hosts = policy.get("tool_hosts") or {}
    network = hosts[spec["outbound"]] if hosts.get(spec.get("outbound")) else label
    return {"network": network, "files": files, "door": door}


def _lane(spec: dict, model: str | None) -> str | None:
    if not spec["thinks"]:
        return _NO_MODEL
    if spec["kind"] == "job":
        # A job asks in the console on the background role's model.
        got = resolve_mod.resolve("background")
        pinned_here = not got.members and got.why == resolve_mod.NO_LOCAL_BACKGROUND
        return "local only" if pinned_here or (got.members and got.members[0][0] == LOCAL_PROVIDER_SLUG) else model or "chat"
    return model


def _scalar(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


#: Whose events are whose. A job principal owns the events of runs stamped with its job; the
#: session owns the events of runs no job started; the critic owns the rows the meter filed
#: under its purpose, wherever it was written: the interactive critic files its rows on the
#: session's own trace, so the session and job queries leave that purpose out and the critic's
#: tokens, cost and model are counted once. Anything else has no attributable events, so its figures are absent.
_EVENTS_OF = {
    "job": "SELECT {cols} FROM events e JOIN runs r ON r.trace_id = e.trace_id "
           "WHERE r.job = ? AND e.ts >= ? AND e.purpose IS NOT 'critic'",
    "turn": "SELECT {cols} FROM events e JOIN runs r ON r.trace_id = e.trace_id "
            "WHERE r.job IS NULL AND COALESCE(r.source, '') <> 'overhead' AND e.ts >= ? "
            "AND e.purpose IS NOT 'critic'",
    "reviewer": "SELECT {cols} FROM events e WHERE e.purpose = ? AND e.ts >= ?",
}
_SPEND = ("COALESCE(SUM(e.tokens_in + e.cache_read + e.cache_write + e.tokens_out), 0), "
          "COALESCE(SUM(e.cost), 0.0), COUNT(*)")


def _events_args(spec: dict, since: int) -> tuple[str, tuple] | None:
    sql = _EVENTS_OF.get(spec["kind"])
    if sql is None:
        return None
    key = spec.get("job") or spec.get("purpose")
    return sql, ((key, since) if key else (since,))


def _spend(conn: sqlite3.Connection, spec: dict, since: int) -> dict:
    """Tokens (everything the model read plus what it wrote) and cost since `since`, and what that cost may say (`core/cost/pricestate.py`:
    a model that cost nothing is `local` only when its calls stayed here, and `unpriced` when they left for an endpoint declared free), or all
    absent when no events are attributable to this principal."""
    found = _events_args(spec, since)
    if found is None or not spec["thinks"]:
        return {"tokens": None, "cost": None, "model": None, "price": None}
    sql, args = found
    tokens, cost, calls = conn.execute(sql.format(cols=_SPEND), args).fetchone()
    model = _scalar(conn, sql.format(cols="e.model") + " AND e.model IS NOT NULL "
                    "ORDER BY e.ts DESC LIMIT 1", args)
    price = pricestate.by_key(conn.execute(sql.format(cols=f"'' AS k, {pricestate.COLUMNS}") + " GROUP BY k, e.model", args))
    return {"tokens": int(tokens), "cost": float(cost), "model": model, "calls": int(calls),
            "price": price[""]["price"] if "" in price else "none"}


def _last_run_and_state(conn: sqlite3.Connection, spec: dict, since: int) -> tuple[dict | None, str]:
    """The newest run of this principal, and whether one is in flight. One row, no window."""
    if spec["kind"] == "job" or spec.get("clock"):
        job = spec.get("job")
        where, args = ("WHERE job = ?", (job,)) if job else ("", ())
        row = conn.execute(
            f"SELECT job, COALESCE(started_ts, scheduled_for) AS ts, status, reason FROM job_runs "
            f"{where} ORDER BY scheduled_for DESC, id DESC LIMIT 1", args).fetchone()
        busy = _scalar(conn, "SELECT COUNT(*) FROM job_runs WHERE status = 'running'"
                       + (" AND job = ?" if job else ""), args)
        last = None if row is None else {
            "ts": row["ts"], "status": row["status"], "what": None if job else row["job"],
            "reason": row["reason"]}
        return last, "working" if busy else "idle"
    if spec["kind"] == "turn":
        row = conn.execute(
            "SELECT started_ts AS ts, status FROM runs WHERE job IS NULL "
            "AND COALESCE(source, '') <> 'overhead' ORDER BY started_ts DESC LIMIT 1").fetchone()
        busy = _scalar(conn, "SELECT COUNT(*) FROM runs WHERE job IS NULL AND status = 'running' "
                       "AND started_ts >= ?", (since,))
        last = None if row is None else {"ts": row["ts"], "status": run_state(row["status"]),
                                         "what": None, "reason": None}
        return last, "working" if busy else "idle"
    if spec["kind"] == "reviewer":
        # The newest verdict the critic stored, as the page words it: "concur on write_file".
        said = conn.execute(
            "SELECT requested_at AS ts, critic_verdict AS status, tool AS what, critic_reason "
            "AS reason FROM approvals WHERE critic_verdict IN " + _SAID +
            " ORDER BY requested_at DESC, id DESC LIMIT 1").fetchone()
        if said is not None:
            return dict(said), "idle"
        ts = _scalar(conn, "SELECT MAX(ts) FROM events WHERE purpose = ?", (spec["purpose"],))
        return (None if ts is None else {"ts": ts, "status": "judged", "what": None,
                                         "reason": None}), "idle"
    return None, "idle"


#: The verdicts the critic returned, a reviewer's own words; `unreviewed` is a card nobody
#: judged (the wall ran out) and is not an opinion, so it is neither counted nor last activity.
_SAID = "('concur', 'challenge', 'unavailable')"


def _verdicts_today(conn: sqlite3.Connection, since: int) -> dict:
    """`{concur, challenge}` summed from the stored verdicts of cards asked today; no table."""
    found = dict(conn.execute(
        "SELECT critic_verdict, COUNT(*) FROM approvals WHERE requested_at >= ? "
        "AND critic_verdict IN ('concur', 'challenge') GROUP BY critic_verdict",
        (since,)).fetchall())
    return {"concur": int(found.get("concur", 0)), "challenge": int(found.get("challenge", 0))}


def _principal(conn: sqlite3.Connection, name: str, spec: dict, policy: dict,
               since: int) -> dict:
    spend = _spend(conn, spec, since)
    last, state = _last_run_and_state(conn, spec, since)
    job = (_jobs(policy).get(spec.get("job")) or {}) if spec.get("job") else {}
    return {
        "name": name, "title": spec["title"], "role": spec["role"], "never": spec["never"],
        "kind": spec["kind"], "tier": TIER_OF_KIND[spec["kind"]], "runs_in": spec["runs_in"],
        "box": spec.get("box"), "job": spec.get("job"), "reaches": _reaches(spec, policy),
        "route": spec.get("route") or spec["reach"][2],
        "scope": job.get("scope") or spec.get("scope"), "lane": _lane(spec, spend["model"]),
        "thinks": spec["thinks"], "taint": spec.get("taint"), "state": state, "last_run": last,
        "tokens_today": spend["tokens"], "cost_today": spend["cost"], "price_today": spend["price"],
        **({"verdicts": _verdicts_today(conn, since)} if spec["kind"] == "reviewer" else {}),
    }


def agents_dict(conn: sqlite3.Connection, policy: dict, *, now_ms: int,
                decisions_today: int | None, chain: dict | None) -> dict:
    """The roster, the legend and the gate, as one payload.

    `decisions_today` is read by the caller through the audit reader `GET /audit` uses and is
    `None` when the instance keeps no audit log; `chain` is `core.jobs.chainstate.state`.
    """
    since = day_start_ms(now_ms)
    principals = [_principal(conn, name, spec, policy, since)
                  for name, spec in PRINCIPALS.items() if spec["named_by"](policy)]
    routes = list(DOOR_ROUTES)
    return {"count": len(principals), "principals": principals, "tiers": dict(TIERS),
            "door": {"routes": routes, "decisions_today": decisions_today, "chain": chain}}
