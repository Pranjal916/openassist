"""A turn and the background tasks it started, as one read: `GET /api/v1/runs/{id}/subagents`.

The tree is two levels because nesting stops at one (`core/agent/subagents/tasks.MAX_DEPTH`): the run
asked about, and every run whose `parent_trace_id` is it. Each node carries what the Watch view
draws on it — the title the parent gave the task, how hard it asked (`effort`) and why the route
answered (`route_why`), where it stands, what it has spent, and the card it is waiting on.

THREE STATEMENTS, WHATEVER THE FAMILY'S SIZE. The root and its children come back in one
(`TREE_SQL`, on `idx_runs_parent`) with their spend summed in the same pass; the cards on all of
them in one more, and only when a node can still be waiting on one; what the children were
given (scope, box) in a third. A view that refetches this
on every `runs` revision must not pay per child.

A CARD IS PENDING ONLY WHILE ITS RUN CAN STILL USE THE ANSWER — `needs_approval` or `running`,
the same line `core/security/approvals._MOOT` draws for the queue — so a task that ended with a
card nobody answered is not drawn as waiting on you. The card's words are the exact action it
holds, never its rule's category (the invariant cards themselves keep); the card itself, and the
decision, stay in the thread and on Activity.

A RETRY NAMES THE TASK IT RETRIES (`escalated_from`, migration 093): a stuck light task's one
re-run on the chat chain is a sibling under the same spawn call, and the Watch tree draws it as
"retry of <title>". It borrows no model from that spawn call's answer — the spawn named the
LIGHT model — so until it starts it names none.

A STORE BEHIND MIGRATION 092 HAS NO PARENT LINK, so no run on it can have started a task: the
tree there is the run alone (`ROOT_SQL`), the answer the spawn step's join gives on the same
store (`core/views/reads/trace._children_by_call`), never a 500 for a column the door has not added.
A store at 092 has the family and not the retry link, which reads as absent (`TREE_SQL_092`).

WHAT A CHILD WAS GIVEN IS READ BACK, NEVER RE-DECIDED: its `scope` is the name its spawn
checkpointed (`subagent_spec`, no new column) resolved against the policy's `scopes`, and a task
spawned without one reads `None` — the parent's scope unchanged. A name the policy no longer
defines reads `known: False` with no tools (the gateway refuses everything for it), never `None`.
The tools drawn are cut to the
parent's, so a node can never be drawn wider than the run that started it. Its `box` is the first
session box one of its own calls ran in (`tool_outputs.box`, migration 099), absent before that,
and `outside` is whether its own calls took in outside text (`trace.read_outside`: the session's
posture on `runs.posture_internet` would label every run of a session that read a page).
One more statement for the whole family, none for a run alone.

A pure read, like everything in this package.
"""

from __future__ import annotations

import sqlite3

from core.db import events as events_db
from core.views.reads import trace
from core.util import stayed as stayed_mod
from core.security import rails, rulewords
from core.security.cardframe import card_headline
from core.types import provider_of

DEPTH_BOUND = "subagent_tree_depth_max"
rails.agent_required_positive_int(DEPTH_BOUND)   # a bad or missing key stops the start

__all__ = ["ROOT_SQL", "TREE_SQL", "TREE_SQL_092", "subagent_tree"]

#: The root and its children with their spend, in one pass. `model` is the row's once the task
#: has started; before that, the model its spawn answered the parent with (the spawn tool's own
#: output, keyed by the parent's run and the spawn's call) — and only for the task that answer
#: names, since a retry shares the call — so a queued node still names what it will run on. A
#: correlated scalar subquery, not a JOIN: `tool_outputs` can hold more than one row under one
#: span (migration 094, a resumed leg's reply re-mints an earlier call's id), and a JOIN that
#: fanned out on a collision would multiply the `events` JOIN beside it and double-count the
#: child's own summed spend. Children come in the order they were spawned — `rowid`, since
#: `start_run` rewrites `started_ts` when a queued task finally begins.
_TREE_SQL = (
    "SELECT r.trace_id, r.parent_trace_id, r.parent_span_id, r.title, r.effort, r.status, "
    "       r.route_why, r.adapter, r.depth, r.started_ts, r.ended_ts, {escalated_from} AS escalated_from, "
    "       COALESCE(NULLIF(r.model, ''), ("
    "           SELECT json_extract(o.output, '$.model') FROM tool_outputs o "
    "           WHERE o.trace_id = r.parent_trace_id AND o.span_id = r.parent_span_id "
    "             AND json_valid(o.output) AND json_extract(o.output, '$.subagent') = r.trace_id "
    "           LIMIT 1"
    "       )) AS model, "
    "       COALESCE(SUM(e.tokens_in), 0) AS tokens_in, "
    "       COALESCE(SUM(e.tokens_out), 0) AS tokens_out, "
    "       COALESCE(SUM(e.cost), 0.0) AS cost, {where} "
    "FROM runs r "
    "LEFT JOIN events e ON e.trace_id = r.trace_id "
    "WHERE r.trace_id = ? OR r.parent_trace_id = ? "
    "GROUP BY r.trace_id ORDER BY r.depth, r.rowid")
TREE_SQL = _TREE_SQL.format(escalated_from="r.escalated_from", where=stayed_mod.COLUMNS)
#: The same read on a store at 092, which has the parent link and not yet the retry link or where a call ran: no call recorded it, so none says.
TREE_SQL_092 = _TREE_SQL.format(escalated_from="NULL", where=stayed_mod.UNSAID)

#: The run by itself, on a store behind 092: `TREE_SQL`'s node with the columns 092 adds spelled
#: as the values every pre-092 run has — no parent, no title, no route, depth 0.
ROOT_SQL = (
    "SELECT r.trace_id, NULL AS parent_trace_id, NULL AS parent_span_id, NULL AS title, "
    "       NULL AS effort, r.status, NULL AS route_why, r.adapter, 0 AS depth, r.started_ts, "
    "       r.ended_ts, NULL AS escalated_from, NULLIF(r.model, '') AS model, "
    "       COALESCE(SUM(e.tokens_in), 0) AS tokens_in, "
    "       COALESCE(SUM(e.tokens_out), 0) AS tokens_out, "
    "       COALESCE(SUM(e.cost), 0.0) AS cost, " + stayed_mod.UNSAID + " "
    "FROM runs r LEFT JOIN events e ON e.trace_id = r.trace_id "
    "WHERE r.trace_id = ? GROUP BY r.trace_id")

#: Where a card can still be answered: `approvals._MOOT`'s complement, spelled for a node.
_ANSWERABLE = ("needs_approval", "running")

#: Every undecided card on the given runs, with the preview the guard spooled for it. The
#: preview is joined on the run AND the call: every route-level pause shares one sentinel span
#: (`core/security/audit.ROUTE_GATE_SPAN`), so a join on the span alone would lend one run's
#: action to another's card.
_CARDS_SQL = (
    "SELECT a.id, a.trace_id, a.tool, a.rule, a.ns, p.kind, p.ns AS shown_ns, p.path, "
    "       p.expected_sha256, p.why, p.diff, p.tool AS shown_tool, p.action "
    "FROM approvals a LEFT JOIN approval_previews p "
    "     ON p.span_id = a.span_id AND p.trace_id = a.trace_id "
    "WHERE a.decided_at IS NULL AND a.trace_id IN ({marks}) "
    "ORDER BY a.requested_at, a.id")

#: How much of a held action names the card on a node. The node is a line; the card has it all.
_WORDS_CUT = 200


def _card_words(row: sqlite3.Row) -> str:
    """What the card asks, in one line: the sentence the card itself leads with when it can be
    composed from the action, else the action's own first line, else the rule's sentence."""
    shown = None
    if row["kind"]:
        shown = {"kind": row["kind"], "ns": row["shown_ns"], "path": row["path"],
                 "expected_sha256": row["expected_sha256"], "why": row["why"],
                 "diff": row["diff"], "tool": row["shown_tool"], "action": row["action"]}
    try:
        sentence, source = rulewords.action_sentence(row["rule"], tool=row["tool"],
                                                     ns=row["ns"], preview=shown)
    except Exception:                                                   # noqa: BLE001
        # A malformed stored preview (a BLOB diff) loses its sentence, never the tree —
        # `approvals._safe_action_sentence` makes the same promise for the queue.
        sentence, source = rulewords.plain_rule(row["rule"], tool=row["tool"],
                                                ns=row["ns"]), "fallback"
    if source == "action":
        return sentence
    action = str((shown or {}).get("action") or "").strip()
    first = " ".join(card_headline(action, row["shown_tool"] or row["tool"]).split())   # the call's own first row, not the frame
    if not first:
        return sentence
    return first if len(first) <= _WORDS_CUT else f"{first[:_WORDS_CUT - 1]}…"


def _pending_cards(conn: sqlite3.Connection, traces: list[str]) -> dict[str, dict]:
    """The oldest undecided card per run, `{trace_id: {id, preview}}` — one statement."""
    if not traces:
        return {}
    marks = ", ".join("?" for _ in traces)
    cards: dict[str, dict] = {}
    for row in conn.execute(_CARDS_SQL.format(marks=marks), traces).fetchall():
        if row["trace_id"] not in cards:
            cards[row["trace_id"]] = {"id": int(row["id"]), "preview": _card_words(row)}
    return cards


#: The scope and the first box of each given run, in one statement. `{box}` is the column
#: migration 099 adds; a store behind it reads the box as absent.
_SPEC = ("(SELECT {expr} FROM checkpoints c WHERE c.trace_id = r.trace_id "
         "AND c.kind = 'subagent_spec' ORDER BY c.seq DESC LIMIT 1)")
#: A spec that is an object with a string `scope` (or none at all, an old checkpoint) reads;
#: any other spec exists but cannot be read, which `kept_scope` refuses to mint: `broken`.
_SCOPE_OK = ("CASE WHEN NOT json_valid(c.payload) THEN 0 "
             "WHEN json_type(c.payload) != 'object' THEN 0 "
             "ELSE COALESCE(json_type(c.payload, '$.scope'), 'text') = 'text' END")
#: A Heavy helper's spec `kind` (`core/agent/subagents/heavy.KIND`, pinned equal by `tests/subagents/test_heavy.py`); its `angle` rides beside it.
HEAVY = "heavy"

_GIVEN_SQL = (
    "SELECT r.trace_id, "
    + _SPEC.format(expr="CASE WHEN " + _SCOPE_OK + " THEN json_extract(c.payload, '$.scope') END")
    + " AS scope, "
    + _SPEC.format(expr="NOT (" + _SCOPE_OK + ")") + " AS broken, "
    + _SPEC.format(expr="CASE WHEN json_valid(c.payload) AND json_extract(c.payload, '$.kind') = '" + HEAVY + "' "
                   "THEN COALESCE(json_extract(c.payload, '$.angle'), '') END") + " AS angle, "
    "       (SELECT " + events_db.units_sum("e") + " FROM events e "
    "        WHERE e.trace_id = r.trace_id AND e.kind = 'model_call') AS units, "
    "       {box} AS box "
    "FROM runs r WHERE r.trace_id IN ({marks})")
_BOX_SQL = ("(SELECT o.box FROM tool_outputs o WHERE o.trace_id = r.trace_id "
            "AND o.box IS NOT NULL AND o.box != '' ORDER BY o.rowid LIMIT 1)")


#: The scope name of a spec checkpoint that exists and cannot be read; no policy scope is named so.
_UNREADABLE = "\0unreadable"


def _given(conn: sqlite3.Connection, traces: list[str]) -> dict[str, tuple[str, str | None, str | None, int]]:
    """`{trace: (scope name, first box, Heavy angle or None, units)}`. A store behind migration 099 reads every run as having
    no box."""
    marks = ", ".join("?" for _ in traces)
    for box in (_BOX_SQL, "NULL"):
        try:
            rows = conn.execute(_GIVEN_SQL.format(box=box, marks=marks), traces).fetchall()
            break
        except sqlite3.OperationalError as exc:
            if "no such" not in str(exc) or box == "NULL":
                raise
    return {row["trace_id"]: (_UNREADABLE if row["broken"] else row["scope"] or "",
                              row["box"] or None, row["angle"], int(row["units"] or 0)) for row in rows}


def _groups(rows: list[sqlite3.Row], given: dict) -> list[dict]:
    """The Heavy groups among a run's children, in start order: `{id, helpers: {trace: angle}, units, cap}`, one per spawning span."""
    out: dict[str, dict] = {}
    for row in rows:
        _, _, angle, units = given.get(row["trace_id"], ("", None, None, 0))
        if angle is None:
            continue
        group = out.setdefault(row["parent_span_id"], {"id": row["parent_span_id"], "helpers": {}, "units": 0,
                                                       "cap": rails.agent_required_positive_int("max_heavy_group_tokens")})
        group["helpers"][row["trace_id"]] = angle
        group["units"] += units
    return list(out.values())


def _scope_of(name: str, ceiling: list[str]) -> dict | None:
    """The scope `name` grants, its tools cut to `ceiling` (the parent's); None for no scope.
    One the policy no longer defines comes back `known: False` with no tools: the gateway fails
    that capability closed, so it is never drawn as the parent's scope."""
    if not name:
        return None
    grant = rails.scope_grant(name)
    if grant is None:
        return {"name": "" if name == _UNREADABLE else name, "tools": [],
                "of": len(ceiling), "known": False}
    return {"name": name, "tools": sorted(set(grant["tools"]) & set(ceiling)),
            "of": len(ceiling), "known": True}


def scopes_of(conn: sqlite3.Connection, traces: list[str]) -> dict[str, dict | None]:
    """`{trace: scope}` for runs known to be children, as the tree draws it (the spawn step too)."""
    ceiling = sorted(rails.global_allow())
    return {t: _scope_of(given[0], ceiling) for t, given in _given(conn, traces).items()}


def steps_of(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """`trace.steps_of` with the spawn steps' `scope` filled in — the one spelling every reader
    that serves a trace uses, since the trace path itself may not import this module."""
    return trace.steps_of(conn, trace_id, scopes_of=scopes_of)


def _node(row: sqlite3.Row, card: dict | None) -> dict:
    # WHERE IT ANSWERS, so the strip can say Local or Cloud beside the model: `local` is `stayed_mod.stayed`, None until a call says. `provider` is the adapter's slug and
    # only names who answers; it never decides Local.
    return {"provider": provider_of(row["adapter"]), "local": stayed_mod.stayed(row),
            "trace_id": row["trace_id"], "parent_trace_id": row["parent_trace_id"],
            "parent_span_id": row["parent_span_id"], "title": row["title"],
            "effort": row["effort"], "status": row["status"], "model": row["model"],
            "why": row["route_why"], "started": row["started_ts"], "ended": row["ended_ts"],
            "tokens_in": int(row["tokens_in"] or 0), "tokens_out": int(row["tokens_out"] or 0),
            "cost": float(row["cost"] or 0.0), "depth": int(row["depth"] or 0),
            "escalated_from": row["escalated_from"], "pending_card": card}


def subagent_tree(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """`{"root": node, "subagents": [node, …], "groups": [group, …], "depth_max": n}` for run `trace_id`, or `None` for a run this
    store has never seen. A run with no background tasks is a root with empty lists. `groups` are its Heavy groups, read with what
    its children were given (`_given`)."""
    for sql in (TREE_SQL, TREE_SQL_092):
        try:
            rows = conn.execute(sql, (trace_id, trace_id)).fetchall()
            break
        except sqlite3.OperationalError as exc:
            # Only a missing column is a store behind a migration; a locked or broken
            # database is not a run with no subagents, and says so as itself.
            if "no such column" not in str(exc):
                raise
    else:
        rows = conn.execute(ROOT_SQL, (trace_id,)).fetchall()
    root = next((row for row in rows if row["trace_id"] == trace_id), None)
    if root is None:
        return None
    cards = _pending_cards(conn, [row["trace_id"] for row in rows
                                  if row["status"] in _ANSWERABLE])
    ids = [row["trace_id"] for row in rows]
    given = _given(conn, ids) if len(rows) > 1 else {}
    outside = trace.read_outside(conn, ids) if len(rows) > 1 else set()
    ceiling = sorted(rails.global_allow())
    nodes = []
    for row in rows:
        name, box, _, _ = given.get(row["trace_id"], ("", None, None, 0))
        node = _node(row, cards.get(row["trace_id"]))
        node["box"] = box
        node["outside"] = row["trace_id"] in outside
        node["scope"] = _scope_of(name, ceiling) if row is not root else None
        nodes.append(node)
    return {"root": nodes[rows.index(root)],
            "subagents": [n for row, n in zip(rows, nodes) if row is not root],
            "groups": _groups(rows, given),
            # How deep the screen may draw this tree before it cuts a branch and counts
            # what is below: `agent.subagent_tree_depth_max`, so the cut is the server's.
            "depth_max": rails.agent_required_positive_int(DEPTH_BOUND)}
