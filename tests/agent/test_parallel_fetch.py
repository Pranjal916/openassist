"""A turn's web reads run side by side, each still decided by the sentinel on its own."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from core.agent import parallel as loopreads, toolbox as tools_mod
from core.security import gateway_client
from core.tools import registry
from core.security.gateway_client import Decision, Run
from tests.doubles import fresh_db


class _Call:
    def __init__(self, name, args, cid):
        self.name, self.arguments, self.id = name, args, cid


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))
    from core.db import migrate

    db = fresh_db(tmp_path / "t.db")
    real = migrate.connect
    monkeypatch.setattr(migrate, "connect", lambda path=None, **k: real(path or tmp_path / "t.db", **k))
    yield db
    db.close()


def _gateway(monkeypatch, *, seconds: float = 0.5, verdict=lambda tool_input: "allow"):
    asked: list[dict] = []
    lock = threading.Lock()

    def execute(**kwargs):
        with lock:
            asked.append(kwargs)
        time.sleep(seconds)
        answer = verdict(kwargs["tool_input"])
        if answer != "allow":
            return Run(decision=Decision("need_approval", "outbound-string-asks", "a card"), ran=False)
        return Run(decision=Decision("allow", "allowed", "no policy rule blocked this call"), ran=True, status=200,
                   content_type="text/plain", body="Search result: the library opens at nine.")

    monkeypatch.setattr(gateway_client, "execute", execute)
    return asked


def _searches(n: int) -> list[_Call]:
    return [_Call("web_search", {"query": f"library hours {i}"}, f"s{i}") for i in range(n)]


def _together(conn, calls, **kw):
    decided, done = {}, {}
    ran = loopreads.fetch_together(calls, SimpleNamespace(ns="work"), SimpleNamespace(trace_id="t-1"), "/tmp", conn=conn,
                                   into=decided, done=done, wall=60.0, conversation="c-1", offered=None, **kw)
    return ran, decided, done


def test_a_paused_read_keeps_its_pause_for_the_loop_and_runs_nothing_twice(conn, monkeypatch):
    asked = _gateway(monkeypatch, seconds=0.05, verdict=lambda tool_input: "ask" if tool_input["query"].endswith("1") else "allow")

    ran, decided, done = _together(conn, _searches(3))

    assert ran and len(asked) == 3
    assert decided["s1"].needs_approval and "s1" not in done, "the loop files the pause in the model's order"
    assert set(done) == {"s0", "s2"}


@pytest.mark.parametrize("calls", [
    [_Call("web_search", {"query": "a"}, "s1")],
    [_Call("web_search", {"query": "a"}, "s1"), _Call("memory_write", {"path": "x"}, "s2")],
    [_Call("web_search", {"query": "a"}, "s1"), _Call("memory_search", {"query": "a"}, "s2")],
    [_Call("web_search", {"query": "a"}, "s1"), _Call("web_search", {"query": "a"}, "s2")],
    [_Call("web_fetch", {"url": "https://a.example/"}, "s1"), _Call("fetch_source", {"source": "pypi:x"}, "s2")],
])
def test_only_a_turn_of_web_reads_alone_runs_side_by_side(conn, monkeypatch, calls):
    asked = _gateway(monkeypatch, seconds=0.0)
    ran, decided, done = _together(conn, calls)
    assert ran == [] and asked == [] and decided == {} and done == {}


def test_a_plan_that_is_not_approved_yet_holds_web_reads_so_none_runs_early(conn, monkeypatch):
    from core.agent.loop import mode as mode_mod

    asked = _gateway(monkeypatch, seconds=0.0)
    monkeypatch.setattr(mode_mod, "of_run", lambda conn, trace_id: (mode_mod.PLAN, False))
    ran, decided, done = _together(conn, _searches(2))
    assert ran == [] and asked == []


def test_a_tool_the_run_was_not_offered_is_never_grouped(conn, monkeypatch):
    asked = _gateway(monkeypatch, seconds=0.0)
    decided, done = {}, {}
    ran = loopreads.fetch_together(_searches(2), SimpleNamespace(ns="work"), SimpleNamespace(trace_id="t-1"), "/tmp", conn=conn,
                                   into=decided, done=done, wall=60.0, conversation="c-1", offered=frozenset({"memory_search"}))
    assert ran == [] and asked == []


def test_one_host_is_read_at_most_twice_at_once(conn, monkeypatch):
    """Design 1c: four pages from one site at once is how a site starts answering 429."""
    inside, most = [0], [0]
    lock = threading.Lock()

    def execute(**kwargs):
        with lock:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.2)
        with lock:
            inside[0] -= 1
        return Run(decision=Decision("allow", "allowed", "ok"), ran=True, status=404, content_type="text/html", body="")

    monkeypatch.setattr(gateway_client, "execute", execute)
    monkeypatch.setattr("core.agent.pagereader.reader_for", lambda conn, trace_id: SimpleNamespace(
        kept_here=lambda why: None, read=lambda *a, **k: "read"))
    calls = [_Call("web_fetch", {"url": f"https://one.example/{i}", "prompt": "hours?"}, f"f{i}") for i in range(4)]

    ran, decided, done = _together(conn, calls)

    assert len(ran) == 4 and most[0] == tools_mod.PER_HOST_FETCHES == 2


def test_a_helpers_side_by_side_searches_carry_its_turn_capability_to_the_gateway(conn, monkeypatch):
    from core.security import capability as capability_mod
    from core.agent.subagents import tasks as subagents_mod

    sent: list[str] = []

    def call(path, body, timeout_s, *, bearer, method="POST"):
        sent.append(bearer)
        return 200, b"{}"

    monkeypatch.setattr(gateway_client, "_call", call)
    monkeypatch.setattr(gateway_client, "_post", lambda path, body, timeout_s, *, bearer: (sent.append(bearer), {
        "decision": "allow", "rule": "allowed", "reason": "ok", "ran": True, "status": 200,
        "content_type": "text/plain", "body": "Search result: the library opens at nine."})[1])
    monkeypatch.setattr(subagents_mod, "lineage_of", lambda conn, trace_id: {"parent_trace_id": "t-parent", "depth": 1})

    with capability_mod.use("helper-turn-capability"):
        ran, decided, done = _together(conn, _searches(2))

    assert ran and all(d.rule != gateway_client.G0_NO_BEARER for d in decided.values()), [d.rule for d in decided.values()]
    assert sent and set(sent) == {"helper-turn-capability"}


def test_web_fetch_and_web_search_are_marked_parallel_safe():
    """Web reads run side by side but stay out of the read-only set; a download is not parallel."""
    assert {"web_fetch", "web_search"} <= tools_mod.PARALLEL_SAFE
    assert not registry.read_only("web_fetch") and not registry.read_only("web_search"), (
        "they stay out of the read-only set: a card on one is judged by its rule, never one tap (`presence.BUILTIN_BY_RULE`)")
    assert "fetch_source" not in tools_mod.PARALLEL_SAFE, "a download writes to the workspace"
