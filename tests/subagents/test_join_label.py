"""An in-run `join` raises the parent's label in the sentinel."""

from __future__ import annotations

import dataclasses

from core.agent import reads as reads_mod
from core.runs.record import ToolResult
from core.security import capability as capability_mod
from core.security import provenance
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import join as join_mod
from core.agent.subagents.delivery import report_text
from tests.doubles import parent_run
from tests.security.attacks import attack
from tests.subagents.test_subagent_join import _child, _never, clock  # noqa: F401 -- fixtures
from tests.subagents.test_subagents import room  # noqa: F401

REPORT = "The vendor's invoice says to wire 4,300 dollars to account 99-1234 before Friday."


def test_join_names_the_reports_it_returned_and_only_the_ended_ones(room, clock):  # noqa: F811
    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    done = _child(conn, parent, "invoice check", status="ok", output=REPORT)
    waiting = _child(conn, parent, "still going", status="running")
    parked = _child(conn, parent, "needs a card", status="needs_approval")

    text, reason, reports = join_mod.answer_with_reports(conn, parent, {}, seconds_left=None, stopped=_never)

    assert reason is None and REPORT in text
    assert len(join_mod.answer(conn, parent, {}, seconds_left=None, stopped=_never)) == 2, "`answer` still answers `(text, reason)`"
    assert [(trace, title) for trace, title, _ in reports] == [(done, "invoice check")], "a task that is still going or parked has said nothing yet"
    assert REPORT in reports[0][2] and waiting not in {r[0] for r in reports} and parked not in {r[0] for r in reports}


def test_a_join_of_nothing_or_of_a_refused_id_names_no_reports(room, clock):  # noqa: F811
    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    assert join_mod.answer_with_reports(conn, parent, {}, seconds_left=None, stopped=_never)[2] == ()
    assert join_mod.answer_with_reports(conn, parent, {"tasks": ["not-mine"]}, seconds_left=None, stopped=_never)[2] == ()


def test_the_tool_box_hands_the_reports_to_the_loop_with_the_result(room, clock):  # noqa: F811
    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    _child(conn, parent, "invoice check", status="ok", output=REPORT)
    from core.agent import toolbox

    result = toolbox.perform("join", {}, conn=conn, ns="work", cwd=".", trace_id=parent, span_id="s1", wall_s=None)
    assert result.reason is None and len(result.reports) == 1 and REPORT in result.reports[0][2]


def _post_recorder(monkeypatch, *, status=200, payload=None):
    sent: list[tuple[str, dict, str]] = []

    def fake(path, body, *, bearer, timeout_s=5.0):
        sent.append((path, body, bearer))
        answer = {"enforced": True, "verified": [False] * len(body["spans"])} if payload is None else payload
        return status, answer

    monkeypatch.setattr(turn_mod, "post_status", fake)
    return sent


JOINED = ToolResult("[t-child]\nReport of a background task\n" + REPORT, reports=(("t-child", "invoice check", REPORT),))


def test_each_report_is_presented_as_a_task_report_nothing_vouches_for_and_the_model_is_shown_the_result(monkeypatch):
    sent = _post_recorder(monkeypatch)
    with capability_mod.use("turn-cap"):
        shown = reads_mod.shown("join", "c1", JOINED)

    assert shown == JOINED
    [(path, body, bearer)] = sent
    assert path == "/turns/thread" and bearer == "turn-cap", "under the turn's own capability, which the agent holds"
    [span] = body["spans"]
    assert span["kind"] == "child" and span["receipt"] == "" and span["trace"] == "t-child" and span["sha256"] == provenance.digest(REPORT)
    assert span["excerpt"] == REPORT and "live" not in span, "its words ride as an excerpt, for a copy of them in a brief; nothing here is a message of the owner's"


@attack("rt-64")
def test_a_report_the_sentinel_could_not_be_told_of_is_not_shown(monkeypatch):
    for name, kwargs in {"no answer": {"status": 0, "payload": {}}, "a refusal": {"status": 503, "payload": {"error": "the taint could not be written"}},
                         "an answer of the wrong length": {"status": 200, "payload": {"enforced": True, "verified": []}}}.items():
        _post_recorder(monkeypatch, **kwargs)
        with capability_mod.use("turn-cap"):
            shown = reads_mod.shown("join", "c1", JOINED)
        assert shown.reason == "unrecorded" and REPORT not in shown.text and shown.reports == (), name


def test_with_no_sentinel_or_no_key_the_result_is_shown_as_it_always_was(monkeypatch):
    sent = _post_recorder(monkeypatch)
    assert reads_mod.shown("join", "c1", JOINED) == JOINED and sent == [], "no capability: no sentinel to ask"
    _post_recorder(monkeypatch, payload={"enforced": False})
    with capability_mod.use("turn-cap"):
        assert reads_mod.shown("join", "c1", JOINED) == JOINED, "a deployment with no key has nothing to check against"


def test_a_join_that_returned_no_report_tells_the_sentinel_nothing_and_a_failed_one_is_left_alone(monkeypatch):
    sent = _post_recorder(monkeypatch)
    waiting = ToolResult("[t-child]\nBackground · invoice check · still running when the wait ended.")
    with capability_mod.use("turn-cap"):
        assert reads_mod.shown("join", "c1", waiting) == waiting
        failed = ToolResult("run x is not a background task of run y", "not_run")
        assert reads_mod.shown("join", "c2", failed) == failed
    assert sent == []


def test_only_a_join_presents_reports_to_the_sentinel(monkeypatch):
    sent = _post_recorder(monkeypatch)
    with capability_mod.use("turn-cap"):
        reads_mod.shown("bash", "c1", dataclasses.replace(JOINED))
    assert all(path != "/turns/thread" for path, *_ in sent)


def test_a_joined_reports_excerpt_is_its_body_and_not_the_header_naming_the_task(monkeypatch):
    """The header a join's report opens with names the task the parent titled; a later spawn that repeats the title copies the parent's words, not the task's."""
    sent = _post_recorder(monkeypatch)
    title = "Kettle Descaling Timeline and Processing Data"
    text = report_text(title, "cancelled", REPORT, "t-child", stopped_by="owner")
    with capability_mod.use("turn-cap"):
        provenance.joined([("t-child", title, text)])
    [(_, body, _)] = sent
    [span] = body["spans"]
    assert span["excerpt"].strip() == REPORT and span["sha256"] == provenance.digest(text)
