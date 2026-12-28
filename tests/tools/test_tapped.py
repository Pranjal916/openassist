"""One parked call, run once on the owner's tap (`core/tools/tapped.py`, `POST /perform` of `core/cell/api.py`;
docs/specs/park-resume.md, "One tap, one call")."""

from __future__ import annotations

import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.cell import api
from core.clients import cell as cell_client
from core.sandbox.rooms import RoomsBroker
from core.security import capability as capability_mod
from core.security import gateway_client
from core.security.gateway_client import Decision
from core.tools import tapped
from core.tools.tapped import Tap, perform_here
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.tools.test_mcp_in_a_room import Broker, refused
from tests.tools.test_watchread import CALL_TICKET, NODES, Sentinel, TOKEN, answered

TAP = Tap(approval_id="41", digest="create_issue title=x", sha256="ab" * 32, mac="cd" * 32, decided_at="1762400000000")
TRACE, SPAN, CWD = "task-leg:night-1", "toolu_span_9", "/data/scratch/night-1"


@pytest.fixture
def sentinel(monkeypatch) -> Sentinel:
    fake = Sentinel()
    monkeypatch.setattr(gateway_client, "authorize", fake)
    return fake


@pytest.fixture
def broker() -> Broker:
    return Broker()


@pytest.fixture
def installed(world, broker, sentinel, monkeypatch):  # noqa: F811
    world.install()
    monkeypatch.setattr(tapped, "RoomsBroker", lambda: RoomsBroker(broker))
    return world


@pytest.fixture(autouse=True)
def in_flight():
    """The capability the tap minted, as the agent's route sets it for the call."""
    with capability_mod.use("perform-capability"):
        yield


def perform(world, tool: str = "create_issue", args: dict | None = None, **over):  # noqa: F811
    fields = {"trace": TRACE, "span": SPAN, "ns": "work", "cwd": CWD, "tap": TAP, "store": world.store, **over}
    return perform_here("widgets", tool, {"title": "x"} if args is None else args, **fields)


def test_perform_presents_the_files_ns_cwd_and_span(installed, broker, sentinel):
    broker.answers = [answered()]
    got = perform(installed)
    assert got.data == NODES and got.says == ""
    ask = sentinel.calls()[0]
    assert (ask["trace_id"], ask["span_id"], ask["ns"], ask["cwd"]) == (TRACE, SPAN, "work", CWD)
    assert ask["tool"] == "mcp__widgets__create_issue" and ask["tool_input"] == {"title": "x"} and ask["declared_tools"] == ["mcp__widgets__create_issue"]
    assert (ask["approval_id"], ask["approved_tool"], ask["approved_digest"], ask["approved_sha256"], ask["approval_mac"],
            ask["approval_decided_at"]) == ("41", "mcp__widgets__create_issue", TAP.digest, TAP.sha256, TAP.mac, TAP.decided_at)
    assert not ask.get("approval_scope"), "a tap on a morning card is for once: no scope travels"
    assert not ask.get("unattended"), "the sentinel knows the task from the capability's principal and takes no word from the body"
    assert ask["runner_boot"] == Broker.boot(1), "the ticket is bound to the room's boot id"
    ((_, path, body, _),) = broker.asked("POST", "/call")
    assert path == f"/v1/rooms/{Broker.room(1)}/call" and body["ticket"] == CALL_TICKET and body["arguments"] == {"title": "x"}
    assert broker.stops() == [Broker.room(1)], "the room lives for the call alone"
    assert set(sentinel.capabilities) == {"perform-capability"}


def test_perform_raises_no_card(installed, broker, sentinel):
    """A pause on this tap is 'did not run' with the reason: no approval is filed from here."""
    sentinel.answers["mcp__widgets__create_issue"] = Decision("need_approval", "approval-unverified", "the tap does not verify")
    got = perform(installed)
    assert got.data is None and "did not run" in got.says and "approval-unverified" in got.says
    assert broker.asked("POST", "/call") == [] and broker.stops() == [Broker.room(1)]
    imported = {getattr(value, "__name__", "") for value in vars(tapped).values() if isinstance(value, types.ModuleType)}
    assert not any(name.startswith(("core.db", "core.security.approval", "core.security.audit")) for name in imported), (
        "this path holds no database and no approvals to file a card in")


def test_a_refusal_is_the_answer_and_the_call_is_never_posted(installed, broker, sentinel):
    sentinel.answers["mcp__widgets__create_issue"] = Decision("deny", "plugin-tool-off", "create_issue is off")
    got = perform(installed)
    assert got.data is None and "[plugin-tool-off]" in got.says and broker.asked("POST", "/call") == []


def test_perform_needs_a_capability(installed, broker, sentinel):
    """`capability.use("")` is a no-op that leaves whatever was ambient, so the standing token would stand in."""
    with capability_mod.clear():
        got = perform(installed)
    assert got.data is None and "capability" in got.says
    assert sentinel.asked == [] and broker.seen == []


def test_an_incomplete_tap_runs_nothing(installed, broker, sentinel):
    got = perform(installed, tap=Tap(approval_id="41", digest="", sha256=TAP.sha256, mac=TAP.mac, decided_at=TAP.decided_at))
    assert got.data is None and "tap" in got.says and sentinel.asked == [] and broker.seen == []


def test_a_room_that_will_not_start_says_why_and_asks_nothing(installed, broker, sentinel):
    broker.start_answer = refused(500, "engine", "the engine would not start it")
    got = perform(installed)
    assert got.data is None and "its room could not be started" in got.says and sentinel.calls() == []


def test_a_failure_after_the_sentinels_yes_is_the_agents_report(installed, broker, sentinel):
    broker.answers = [(500, {"error": {"code": "deadline", "message": "the room ran out of time"}})]
    got = perform(installed)
    assert got.data is None and got.says, "the sentinel said yes and the room failed: the card reports it, and settle says the tap is spent"


class Agent:
    def __init__(self, monkeypatch) -> None:
        monkeypatch.setenv("OPENASSIST_CELL_TOKEN", TOKEN)
        app = FastAPI()
        api.mount(app)
        self.client = TestClient(app)

    def post(self, **over):
        body = {"plugin": "widgets", "tool": "create_issue", "args": {"title": "x"}, "trace_id": TRACE, "span_id": SPAN, "ns": "work",
                "cwd": CWD, "tap": TAP.to_wire(), "capability": "perform-capability", **over}
        return self.client.post("/perform", json=body, headers={"Authorization": f"Bearer {TOKEN}"})


@pytest.fixture
def agent(monkeypatch) -> Agent:
    return Agent(monkeypatch)


def test_the_route_runs_the_call_under_the_capability_in_the_body(installed, agent, broker, sentinel):
    broker.answers = [answered()]
    with capability_mod.clear():
        answer = agent.post()
    assert answer.status_code == 200 and answer.json() == {"data": NODES}
    assert set(sentinel.capabilities) == {"perform-capability"}
    assert sentinel.calls()[0]["approval_id"] == "41"


@pytest.mark.parametrize("capability", ["", "   "], ids=["empty", "blank"])
def test_the_route_refuses_a_call_with_no_capability_before_anything_starts(installed, agent, broker, sentinel, capability):
    with capability_mod.clear():
        answer = agent.post(capability=capability)
    assert answer.status_code == 403
    assert sentinel.asked == [] and broker.seen == []


@pytest.mark.parametrize("over", [{"tap": None}, {"tap": {"approval_id": "41"}}, {"args": "x"}, {"span_id": ""}, {"plugin": ""}],
                         ids=["no-tap", "half-a-tap", "args-not-an-object", "no-span", "no-plugin"])
def test_the_route_wants_the_whole_call_and_the_whole_tap(installed, agent, broker, sentinel, over):
    answer = agent.post(**over)
    assert answer.status_code == 400 and sentinel.asked == [] and broker.seen == []


def test_the_route_is_behind_the_doors_bearer(installed, agent):
    answer = agent.client.post("/perform", json={}, headers={"Authorization": "Bearer nope"})
    assert answer.status_code == 401


def test_the_client_refuses_an_empty_capability_before_it_sends_anything(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("a request was sent with no capability")

    monkeypatch.setattr(cell_client.urllib.request, "urlopen", boom)
    with pytest.raises(cell_client.CellRefused):
        cell_client.post_perform("widgets", "create_issue", {}, trace_id=TRACE, span_id=SPAN, ns="work", cwd=CWD, tap=TAP.to_wire(), capability="")


def test_a_kept_plugins_step_is_refused_again_by_the_agent_and_nothing_is_asked(broker, sentinel):
    """`check_to_allow` refuses it first; the agent holds the same line if a tap reaches it anyway."""
    kept = types.SimpleNamespace(read=lambda name: types.SimpleNamespace(spec=types.SimpleNamespace(session="chat")))
    got = perform_here("browser", "browser_click", {"ref": "e1"}, trace=TRACE, span=SPAN, ns="work", cwd=CWD, tap=TAP, store=kept,
                       broker=RoomsBroker(broker))
    assert got.data is None and "cannot run from a card" in got.says
    assert sentinel.calls() == [] and broker.asked("POST", "/v1/rooms") == []
