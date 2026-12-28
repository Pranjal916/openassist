"""The tree a turn and its background tasks make, read two ways: on the spawn step of the parent's own trace."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.agent.subagents import tasks as subagents
from core.views.reads import subagent_tree
from core.views.reads import subagents as subagents_read
from core.views.reads.trace import TRACE_CONTRACT, steps_of
from core.types import Caps, Event
from tests.doubles import fresh_db

T0 = 1_000_000
PARENT = "t-parent"


def _parent(conn, trace: str = PARENT) -> SqliteEventSink:
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "look into the boat", "work", "cheap", "provider:custom", Caps(), T0,
                   raw_prompt="look into the boat", model="stub-large")
    return sink


def _spawn_call(trace: str, span: str, ts: int, *, says: str = "",
                status: str = "ok") -> Event:
    return Event(trace_id=trace, span_id=span, kind="tool_call", ts=ts, tool="spawn",
                 status=status, latency_ms=4, input_summary="research the boat",
                 tool_input={"task": "find the boat's name", "title": "boat name"}, says=says)


def _spawned(child: str, model: str = "custom/stub-small") -> str:
    """What `subagents.spawn` answers the model, for a child it started."""
    return json.dumps({"subagent": child, "title": "boat name", "status": "queued",
                       "model": model, "why": "effort=light → background models",
                       "note": "Runs in the background; its report lands in this chat."})


def _child(conn, span: str, *, title: str = "boat name", effort: str = "light",
           why: str = "effort=light → background models", parent: str = PARENT) -> str:
    return subagents.create_row(conn, parent, span, title=title, effort=effort,
                                route_why=why, task=f"find: {title}")


def _run_child(conn, child: str, *, tokens: tuple[int, int] = (120, 30), cost: float = 0.002,
               status: str | None = None) -> None:
    """Start the child the way its worker does and give it one priced model call."""
    sink = SqliteEventSink(conn)
    sink.start_run(child, "A task handed to you from a chat", "work", "cheap",
                   "provider:custom", Caps(), T0 + 500, model="stub-small")
    sink.emit(Event(trace_id=child, span_id=f"{child}-m1", kind="model_call", ts=T0 + 600,
                    provider="custom", model="stub-small", tier="cheap", tokens_in=tokens[0],
                    tokens_out=tokens[1], cost=cost, latency_ms=90))
    if status:
        conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, child))
        conn.commit()


def _spawn_step(trace: dict) -> list[dict]:
    return [s for s in trace["steps"] if s["kind"] == "tool_call" and s["tool"] == "spawn"]


def test_a_spawn_step_names_the_subagent_it_started(db):
    sink = _parent(db)
    sink.emit(Event(trace_id=PARENT, span_id="m1", kind="model_call", ts=T0 + 10,
                    provider="custom", model="stub-large", tier="cheap", latency_ms=5))
    child = _child(db, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, says=_spawned(child)))
    sink.emit(Event(trace_id=PARENT, span_id="call-mem", kind="tool_call", ts=T0 + 30,
                    tool="memory_search", latency_ms=3, tool_input={"query": "boat"}))

    trace = steps_of(db, PARENT)

    assert trace["contract"] == f"trace/{TRACE_CONTRACT}" == "trace/2", (
        "an additive field must not bump the trace contract")
    (spawn,) = _spawn_step(trace)
    assert spawn["subagents"] == [{
        "trace_id": child, "title": "boat name", "status": "queued", "effort": "light",
        # Not started yet, so `runs.model` is empty: the model the spawn answered with.
        "model": "custom/stub-small", "why": "effort=light → background models",
        "outside": False, "scope": None}]
    other = next(s for s in trace["steps"] if s.get("tool") == "memory_search")
    assert "subagents" not in other, "only a spawn step carries the field"


def test_a_started_subagent_names_the_model_its_row_says(db):
    sink = _parent(db)
    child = _child(db, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, says=_spawned(child, "custom/planned")))
    _run_child(db, child)

    (spawn,) = _spawn_step(steps_of(db, PARENT))

    assert spawn["subagents"][0]["model"] == "stub-small"
    assert spawn["subagents"][0]["status"] == "running"


def test_the_join_is_by_the_run_and_the_call_not_the_call_alone(db):
    """A local server numbers its calls per reply (`call_0`), so two runs can hold one span id."""
    mine = _parent(db)
    _parent(db, "t-other")
    their_child = _child(db, "call_0", title="their task", parent="t-other")
    mine.emit(_spawn_call(PARENT, "call_0", T0 + 20, says=json.dumps(
        {"error": "spawn-no-route", "is_error": True, "message": "no model"})))

    (spawn,) = _spawn_step(steps_of(db, PARENT))

    assert spawn["subagents"] == [], f"{their_child} belongs to t-other and leaked onto this run's spawn step"


def test_a_paused_spawn_names_its_subagent_on_the_leg_that_ran_it(db):
    """A spawn held on a card is emitted twice under one span: the pause, then the resumed call."""
    sink = _parent(db)
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, status="needs_approval"))
    child = _child(db, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 90, says=_spawned(child)))

    first, second = _spawn_step(steps_of(db, PARENT))

    assert first["subagents"] == []
    assert [s["trace_id"] for s in second["subagents"]] == [child]


def test_a_challenged_spawn_names_no_subagent_and_the_reissue_names_its_own(db):
    """Since migration 094 a challenged row keeps its own `says` too (`status="challenged"`)."""
    sink = _parent(db)
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, status="challenged",
                          says="Not run. A reviewer challenged this call: too broad."))
    child = _child(db, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 90, says=_spawned(child)))

    challenged, ok = _spawn_step(steps_of(db, PARENT))

    assert challenged["subagents"] == []
    assert [s["trace_id"] for s in ok["subagents"]] == [child]


def test_two_ok_spawns_sharing_a_reminted_span_each_name_only_their_own_child(db):
    """A local server numbers its calls per reply, so two distinct spawns in one run can both land under `call_0`."""
    sink = _parent(db)
    one = _child(db, "call_0", title="one")
    sink.emit(_spawn_call(PARENT, "call_0", T0 + 20, says=_spawned(one)))
    two = _child(db, "call_0", title="two")
    sink.emit(_spawn_call(PARENT, "call_0", T0 + 90, says=_spawned(two)))

    first, second = _spawn_step(steps_of(db, PARENT))

    assert [s["trace_id"] for s in first["subagents"]] == [one]
    assert [s["trace_id"] for s in second["subagents"]] == [two]


def test_a_trace_with_no_spawn_asks_nothing_more(db):
    sink = _parent(db)
    sink.emit(Event(trace_id=PARENT, span_id="call-mem", kind="tool_call", ts=T0 + 30,
                    tool="memory_search", latency_ms=3))
    seen: list[str] = []
    db.set_trace_callback(seen.append)
    try:
        steps_of(db, PARENT)
    finally:
        db.set_trace_callback(None)
    assert not any("parent_trace_id" in sql for sql in seen), seen


def test_a_spawn_step_on_a_database_behind_092_names_no_subagents(tmp_path, monkeypatch):
    """A store behind 092 has no parent link to join on."""
    # Behind 092 for the column this test is about, but 094 still applies: it touches
    # `tool_outputs`/`tool_inputs`, not `runs`, so the two are independent, and the sink
    # this test drives writes through the current (094) side-table shape either way. 139 keys the
    # `messages.kind = 'subagent'` rows that 092 introduced, and `background_route_why` rewrites `runs.route_why`, which 092 introduced, so both stay behind with it.
    before = [m for m in migrations.discover() if m[0] < 92 or (94 <= m[0] and m[0] != 139 and m[1] != "background_route_why")]
    monkeypatch.setattr(migrations, "discover", lambda: before)
    conn = migrations.connect(tmp_path / "old.db")
    migrations.migrate(conn)
    assert "parent_trace_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}
    sink = _parent(conn)
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20))

    (spawn,) = _spawn_step(steps_of(conn, PARENT))
    conn.close()

    assert spawn["subagents"] == []


def test_a_locked_database_is_not_read_as_a_spawn_that_started_nothing(db):
    """The negative control for the store behind 092 on the trace side."""
    import sqlite3

    from core.views.reads import trace as trace_read

    sink = _parent(db)
    child = _child(db, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, says=_spawned(child)))

    class Locked:
        def execute(self, sql, params=()):
            if sql == trace_read._CHILDREN:
                raise sqlite3.OperationalError("database is locked")
            return db.execute(sql, params)

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        steps_of(Locked(), PARENT)


def _card(conn, child: str, *, span: str = "call-fetch",
          action: str = "GET https://example.org/boats?page=2") -> int:
    conn.execute(
        "INSERT INTO approval_previews (span_id, trace_id, kind, ns, diff, tool, action, "
        "created_ms) VALUES (?, ?, 'tool_call', 'work', '', 'web_fetch', ?, ?)",
        (span, child, action, T0))
    cursor = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, ?, 'work', 'web_fetch', 'R:egress-asks', 'an unlisted host', ?)",
        (child, span, T0 + 700))
    conn.commit()
    return int(cursor.lastrowid)


@pytest.fixture
def family(db):
    """A parent turn with three background tasks: one parked on a card, one finished, one still queued."""
    sink = _parent(db)
    parked = _child(db, "call-a", title="boat name")
    done = _child(db, "call-b", title="boat price", effort="standard",
                  why="effort=standard → chat")
    queued = _child(db, "call-c", title="boat dock")
    for span, child in (("call-a", parked), ("call-b", done), ("call-c", queued)):
        sink.emit(_spawn_call(PARENT, span, T0 + 20, says=_spawned(child)))
    _run_child(db, parked, tokens=(100, 20), cost=0.001, status="needs_approval")
    _run_child(db, done, tokens=(300, 40), cost=0.004)
    SqliteEventSink(db).finish_run(done, "ok", T0 + 900, "the boat costs a lot")
    card = _card(db, parked)
    _card(db, done, span="call-late", action="GET https://example.org/late")
    return {"db": db, "parked": parked, "done": done, "queued": queued, "card": card}


def test_the_tree_is_the_root_and_each_subagent_with_its_route_spend_and_card(family):
    db = family["db"]

    tree = subagent_tree(db, PARENT)

    assert tree["root"]["trace_id"] == PARENT
    assert tree["root"]["depth"] == 0 and tree["root"]["parent_span_id"] is None
    by_id = {node["trace_id"]: node for node in tree["subagents"]}
    assert list(by_id) == [family["parked"], family["done"], family["queued"]], (
        "the subagents come in the order they were started")
    keys = {"trace_id", "parent_span_id", "title", "effort", "status", "model", "why",
            "started", "ended", "tokens_in", "tokens_out", "cost", "depth", "pending_card",
            "escalated_from"}
    assert all(set(node) >= keys for node in tree["subagents"])

    parked = by_id[family["parked"]]
    assert (parked["status"], parked["depth"], parked["parent_span_id"]) == (
        "needs_approval", 1, "call-a")
    assert (parked["tokens_in"], parked["tokens_out"]) == (100, 20)
    assert parked["cost"] == pytest.approx(0.001)
    assert parked["why"] == "effort=light → background models"
    assert parked["pending_card"]["id"] == family["card"]
    assert "example.org/boats" in parked["pending_card"]["preview"], 'the tree says what the card asks, not a category'

    done = by_id[family["done"]]
    assert (done["status"], done["effort"], done["model"]) == ("ok", "standard", "stub-small")
    assert done["ended"] == T0 + 900
    assert done["pending_card"] is None, "a card on a run that is over is moot, not pending"

    queued = by_id[family["queued"]]
    assert queued["status"] == "queued" and queued["model"] == "custom/stub-small"
    assert (queued["tokens_in"], queued["cost"]) == (0, 0.0)


def test_the_tree_is_one_indexed_read_and_one_for_the_cards(family):
    """No N+1: one statement for the root and every child (on the parent-link index)."""
    db = family["db"]
    seen: list[str] = []
    db.set_trace_callback(seen.append)
    try:
        subagent_tree(db, PARENT)
    finally:
        db.set_trace_callback(None)
    reads = [sql for sql in seen if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
    assert len(reads) == 4, reads

    # The traced SQL has its parameters inlined; the planner is asked about the reader's own
    # statement instead.
    plan = " ".join(str(tuple(row)) for row in db.execute(
        "EXPLAIN QUERY PLAN " + subagents_read.TREE_SQL, (PARENT, PARENT)).fetchall())
    assert "idx_runs_parent" in plan, plan


def test_a_run_with_no_subagents_is_a_root_alone_and_asks_no_card_query(db):
    _parent(db)
    seen: list[str] = []
    db.set_trace_callback(seen.append)
    try:
        tree = subagent_tree(db, PARENT)
    finally:
        db.set_trace_callback(None)
    assert tree["subagents"] == [] and tree["root"]["trace_id"] == PARENT
    assert tree["root"]["pending_card"] is None
    assert len([sql for sql in seen if sql.lstrip().upper().startswith("SELECT")]) <= 2


def test_the_route_answers_the_tree_and_404s_an_unknown_run(tmp_path, monkeypatch):
    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    sink = _parent(conn)
    child = _child(conn, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, says=_spawned(child)))
    conn.close()
    client = TestClient(create_app(path))

    got = client.get(f"/api/v1/runs/{PARENT}/subagents")
    assert got.status_code == 200
    body = got.json()
    assert body["root"]["trace_id"] == PARENT
    assert [node["trace_id"] for node in body["subagents"]] == [child]

    missing = client.get("/api/v1/runs/never-ran/subagents")
    assert missing.status_code == 404
    assert missing.json() == client.get("/api/v1/runs/never-ran").json(), (
        "the tree's 404 is not the same shape as the run's")


def test_a_database_behind_092_answers_a_root_alone_never_a_500(tmp_path, monkeypatch):
    """A store the door has not migrated to 092 has no parent link: no run on it can have started a subagent."""
    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    before = [m for m in migrations.discover() if m[0] < 92]
    monkeypatch.setattr(migrations, "discover", lambda: before)
    path = tmp_path / "old.db"
    conn = migrations.connect(path)
    migrations.migrate(conn)
    assert "parent_trace_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}
    sink = _parent(conn)
    sink.emit(Event(trace_id=PARENT, span_id="m1", kind="model_call", ts=T0 + 10,
                    provider="custom", model="stub-large", tier="cheap", tokens_in=40,
                    tokens_out=9, cost=0.003, latency_ms=5))
    conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (PARENT,))
    card = _card(conn, PARENT)

    tree = subagent_tree(conn, PARENT)
    conn.close()

    assert tree["subagents"] == []
    root = tree["root"]
    assert (root["trace_id"], root["status"], root["model"]) == (
        PARENT, "needs_approval", "stub-large")
    assert (root["depth"], root["parent_span_id"], root["title"], root["why"]) == (
        0, None, None, None)
    assert (root["tokens_in"], root["tokens_out"]) == (40, 9)
    assert root["cost"] == pytest.approx(0.003)
    assert root["pending_card"]["id"] == card, "the root's own card still shows"

    client = TestClient(create_app(path), raise_server_exceptions=False)
    got = client.get(f"/api/v1/runs/{PARENT}/subagents")
    assert got.status_code == 200, got.text
    assert got.json()["subagents"] == []
    missing = client.get("/api/v1/runs/never-ran/subagents")
    assert missing.status_code == 404
    assert missing.json() == client.get("/api/v1/runs/never-ran").json()


def test_a_locked_database_is_not_read_as_a_run_with_no_subagents(db):
    """The negative control for the store behind 092: only a missing column falls back to the root alone."""
    import sqlite3

    _parent(db)

    class Locked:
        def execute(self, sql, params=()):
            if sql == subagents_read.TREE_SQL:
                raise sqlite3.OperationalError("database is locked")
            return db.execute(sql, params)

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        subagent_tree(Locked(), PARENT)


def test_a_retry_names_the_task_it_retries_and_borrows_no_model_from_its_spawn(family):
    """A stuck light task's retry shares its spawn call, so the spawn's answer — which named the LIGHT model."""
    from core.sessions import store as sessions_mod

    db = family["db"]
    conversation = sessions_mod.create(db, title="c").id
    with db:
        db.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ? "
                   "OR parent_trace_id = ?", (conversation, PARENT, PARENT))
        db.execute("UPDATE runs SET status = 'budget_exceeded' WHERE trace_id = ?",
                   (family["parked"],))
    retry = subagents.create_escalation_row(db, family["parked"], task="find: boat name again",
                                            route_why="retry of a stuck effort=light task")

    by_id = {node["trace_id"]: node for node in subagent_tree(db, PARENT)["subagents"]}

    assert by_id[retry]["escalated_from"] == family["parked"]
    assert by_id[retry]["parent_span_id"] == "call-a" and by_id[retry]["effort"] == "standard"
    assert by_id[retry]["model"] is None
    assert by_id[family["queued"]]["model"] == "custom/stub-small", (
        "a spawned task still names what its own spawn answered")
    assert all(by_id[t]["escalated_from"] is None
               for t in (family["parked"], family["done"], family["queued"]))


def test_a_database_at_092_still_draws_its_family_without_the_retry_link(tmp_path, monkeypatch):
    """A store one migration behind the retry link keeps every child in its tree — only the link reads as absent."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    # Behind 093 for the column this test is about (`escalated_from`), but 094 still applies: it touches
    # `tool_outputs`/`tool_inputs`, not `runs`, so the two are independent, and the sink this test drives
    # writes through the current (094) side-table shape either way.
    before = [m for m in migrations.discover() if m[0] <= 92 or m[0] >= 94]
    monkeypatch.setattr(migrations, "discover", lambda: before)
    conn = migrations.connect(tmp_path / "at-092.db")
    migrations.migrate(conn)
    assert "escalated_from" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}
    sink = _parent(conn)
    child = _child(conn, "call-spawn")
    sink.emit(_spawn_call(PARENT, "call-spawn", T0 + 20, says=_spawned(child)))

    tree = subagent_tree(conn, PARENT)
    conn.close()

    [node] = tree["subagents"]
    assert node["trace_id"] == child and node["escalated_from"] is None
    assert node["model"] == "custom/stub-small"


def _scoped_child(db, span: str, scope: str | None, box: str | None = None) -> str:
    child = _child(db, span)
    if scope is not None:
        db.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) "
                   "VALUES (?, 1, 'subagent_spec', ?, ?)",
                   (child, json.dumps({"effort": "light", "web": False, "scope": scope}), T0))
    if box:
        _run_child(db, child)
        db.execute("INSERT INTO tool_outputs (trace_id, span_id, event_id, output, box) "
                   "VALUES (?, 's1', 1, '{}', ?)", (child, box))
    db.commit()
    return child


def test_a_child_reads_back_its_scope_narrower_than_the_policys_whole_and_its_box(db, monkeypatch):
    from core.security import rails
    monkeypatch.setattr(rails, "_global", lambda key, fallback: {
        "scopes": {"notes-read": {"tools": ["memory_read", "ghost_tool"]}},
        "allow": ["memory_read", "bash", "web_fetch"]}.get(key, fallback))
    _parent(db)
    scoped = _scoped_child(db, "call-a", "notes-read", box="a1b2c3d4e5f60718")
    plain = _scoped_child(db, "call-b", None)

    tree = subagent_tree(db, PARENT)
    by_id = {n["trace_id"]: n for n in tree["subagents"]}

    assert by_id[scoped]["scope"] == {"name": "notes-read", "tools": ["memory_read"],
                                      "of": 3, "known": True}
    assert by_id[scoped]["box"] == "a1b2c3d4e5f60718"
    allowed = set(rails.global_allow())
    assert all(set(n["scope"]["tools"]) <= allowed for n in by_id.values() if n["scope"]), (
        "a node's scope is never wider than its parent's")
    assert by_id[plain]["scope"] is None and by_id[plain]["box"] is None, (
        "a child spawned without a scope has the parent's, unchanged")
    assert tree["root"]["scope"] is None


def test_a_scope_the_policy_no_longer_defines_is_drawn_with_no_tools_never_as_the_parents(db, monkeypatch):
    from core.security import rails
    monkeypatch.setattr(rails, "_global", lambda key, fallback: {
        "scopes": {}, "allow": ["memory_read", "bash"]}.get(key, fallback))
    _parent(db)
    gone = _scoped_child(db, "call-a", "removed-scope")
    tree = subagent_tree(db, PARENT)
    node = next(n for n in tree["subagents"] if n["trace_id"] == gone)
    assert node["scope"] == {"name": "removed-scope", "tools": [],
                             "of": 2, "known": False}


@pytest.mark.parametrize("payload", ["not json", "[1]", '{"scope": null}', '{"scope": 3}'])
def test_a_spec_checkpoint_that_cannot_be_read_is_drawn_with_no_tools_never_as_the_parents(
        db, monkeypatch, payload):
    from core.security import rails
    monkeypatch.setattr(rails, "_global", lambda key, fallback: {
        "scopes": {}, "allow": ["memory_read", "bash"]}.get(key, fallback))
    _parent(db)
    child = _child(db, "call-a")
    db.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) "
               "VALUES (?, 1, 'subagent_spec', ?, ?)", (child, payload, T0))
    db.commit()
    node = next(n for n in subagent_tree(db, PARENT)["subagents"] if n["trace_id"] == child)
    assert node["scope"] == {"name": "", "tools": [], "of": 2, "known": False}


def _call(sink, trace: str, tool: str, *, span: str = "c1", allowed: int = 1,
          status: str = "ok") -> None:
    sink.emit(Event(trace_id=trace, span_id=span, kind="tool_call", ts=T0 + 700, tool=tool,
                    allowed=allowed, status=status, latency_ms=3))


def test_a_child_that_read_outside_text_says_so_on_its_node_and_on_its_spawn_step(db):
    sink = _parent(db)
    read = _child(db, "call-a", title="reader")
    plain = _child(db, "call-b", title="writer")
    for span, child in (("call-a", read), ("call-b", plain)):
        sink.emit(_spawn_call(PARENT, span, T0 + 20, says=_spawned(child)))
    _call(sink, read, "web_fetch")

    by_id = {n["trace_id"]: n for n in subagent_tree(db, PARENT)["subagents"]}
    assert by_id[read]["outside"] is True
    assert by_id[plain]["outside"] is False, "a child that read nothing outside is not labeled"

    spawned = {s["span_id"]: s["subagents"][0] for s in _spawn_step(steps_of(db, PARENT))}
    assert spawned["call-a"]["outside"] is True and spawned["call-b"]["outside"] is False


@pytest.mark.parametrize("tool, allowed, status, outside", [
    ("web_fetch", 1, "ok", True), ("web_search", 1, "ok", True),
    ("mcp__time__now", 1, "ok", True), ("web_fetch", 1, "error", True),
    ("web_fetch", 0, "denied", False), ("web_fetch", 0, "needs_approval", False),
    ("memory_read", 1, "ok", False), ("memory_search", 1, "ok", False)])
def test_a_child_is_labeled_by_the_outside_text_its_own_calls_took_in(db, tool, allowed, status,
                                                                      outside):
    sink = _parent(db)
    child = _child(db, "call-a")
    sink.emit(_spawn_call(PARENT, "call-a", T0 + 20, says=_spawned(child)))
    _call(sink, child, tool, allowed=allowed, status=status)

    (node,) = subagent_tree(db, PARENT)["subagents"]
    (spawn,) = _spawn_step(steps_of(db, PARENT))
    assert node["outside"] is outside and spawn["subagents"][0]["outside"] is outside


def test_a_child_in_a_session_that_read_a_page_is_not_labeled_for_reading_nothing(db):
    """The sentinel's answers carry the SESSION's posture."""
    from core.security import posture
    from core.security.gateway_client import Decision

    sink = _parent(db)
    child = _child(db, "call-a")
    sink.emit(_spawn_call(PARENT, "call-a", T0 + 20, says=_spawned(child)))
    _call(sink, child, "memory_read")
    posture.record(db, child, Decision("allow", "allowed", "", posture_memory=True,
                                       posture_internet=True))

    (node,) = subagent_tree(db, PARENT)["subagents"]
    (spawn,) = _spawn_step(steps_of(db, PARENT))
    assert node["outside"] is False and spawn["subagents"][0]["outside"] is False
    assert steps_of(db, child)["posture"] == {"memory_and_web": "both read"}
    assert steps_of(db, PARENT)["posture"] == {"memory_and_web": "both read"}, (
        "the child's flags rise on its parent's row too: the session's posture, not a read")


def test_a_spawn_step_names_the_scope_its_child_was_narrowed_to(db, monkeypatch):
    from core.security import rails
    monkeypatch.setattr(rails, "_global", lambda key, fallback: {
        "scopes": {"notes-read": {"tools": ["memory_read", "ghost_tool"]}},
        "allow": ["memory_read", "bash", "web_fetch"]}.get(key, fallback))
    sink = _parent(db)
    child = _scoped_child(db, "call-a", "notes-read")
    sink.emit(_spawn_call(PARENT, "call-a", T0 + 20, says=_spawned(child)))

    (spawn,) = _spawn_step(subagents_read.steps_of(db, PARENT))

    assert spawn["subagents"][0]["scope"] == subagent_tree(db, PARENT)["subagents"][0]["scope"] == {
        "name": "notes-read", "tools": ["memory_read"], "of": 3,
        "known": True}
