"""A room asks for a container runtime by name, and the broker starts it only under one its engine lists."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from core.plugins.domain.workload_spec import Runtime
from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import Grants
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, DEFAULT_RUNTIME, RUNTIMES, RoomSpec, RoomSpecError, parse
from core.rooms.ports import EngineError, Handover
from tests.rooms.conftest import DIGEST, PLUGIN, REPO, TICKET, TRACE, derived, start

OWN = RoomSpec(image="registry.example/lock-tool@sha256:" + "c" * 64, command=("tool",))
HEADERS = {"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE}


def lists(fake_docker, *names: str) -> None:
    fake_docker.runtimes = {name: {"path": name} for name in names}


def asked_of(fake_docker) -> list[str]:
    """Everything the fake engine was asked that makes or starts a thing."""
    return [e for e in fake_docker.events if e.split()[0] in ("container.create", "container.start", "network.create")]


def test_the_vocabulary_is_the_plugin_stores_and_the_contracts():
    schema = json.loads((REPO / "contracts" / "workload-spec.schema.json").read_text(encoding="utf-8"))
    assert list(RUNTIMES) == [member.value for member in Runtime] == schema["properties"]["runtime"]["enum"]
    assert DEFAULT_RUNTIME == "runc" and RoomSpec().runtime == DEFAULT_RUNTIME and parse(derived()).runtime == DEFAULT_RUNTIME


@pytest.mark.parametrize("runtime", ["", "RUNC", "runc ", "nvidia", "io.containerd.runc.v2", "kata-runtime", "runc,runsc", 3, None, ["runc"]])
def test_a_runtime_outside_the_vocabulary_is_not_a_room_spec(runtime):
    with pytest.raises(RoomSpecError, match="runtime"):
        parse(derived(runtime=runtime))


def test_the_runtime_is_in_the_digest_the_ticket_is_on_and_travels_in_the_request():
    runc, runsc = parse(derived()), parse(derived(runtime="runsc"))
    assert runc.runtime == "runc" and runsc.runtime == "runsc"
    assert runc.digest() != runsc.digest() != parse(derived(runtime="kata")).digest()
    assert replace(runc, runtime="runsc").digest() == runsc.digest() and runsc.as_request()["runtime"] == "runsc"
    assert parse(runsc.as_request()) == runsc


def test_a_start_that_changes_the_runtime_is_not_the_one_the_ticket_buys(broker, fake_docker, journal):
    """The agent posts the room; hostd re-derives it. A runtime the ticketed digest is not on is refused as any other changed field."""
    lists(fake_docker, "runc", "runsc")
    ticketed = parse(derived()).digest()

    class TicketedVault:
        def __init__(self):
            self.asked: list[str] = []

        def hand_over(self, room, spec, ticket, trace):
            self.asked.append(spec.spec_digest)
            if spec.spec_digest != ticketed:
                raise Refused("secret_refused", "no live decision from the sentinel authorises this start")
            return Handover({}, ())

    vault = TicketedVault()
    broker._vault = vault
    with pytest.raises(Refused) as unsigned:                      # the digest left on the changed spec
        broker.start({**derived(), "runtime": "runsc"}, TICKET, TRACE)
    assert unsigned.value.code == "digest_mismatch" and vault.asked == []
    with pytest.raises(Refused) as resigned:                      # or the agent signs its own: the ticket is not on it
        broker.start(derived(runtime="runsc"), TICKET, TRACE)
    assert resigned.value.code == "secret_refused" and fake_docker.created == []
    assert start(broker) and vault.asked[-1] == ticketed          # control: the derived room starts


def test_the_engine_is_told_the_runtime_by_name_and_a_room_asks_for_runc_when_it_names_none(broker, fake_docker):
    lists(fake_docker, "runc", "runsc")
    plain, strong = start(broker), start(broker, runtime="runsc")

    assert fake_docker.live[f"oa-room-{plain}"].kwargs["runtime"] == "runc"
    assert fake_docker.live[f"oa-room-{strong}"].kwargs["runtime"] == "runsc"


def test_the_runtime_is_the_rooms_and_not_its_proxys(broker, fake_docker):
    lists(fake_docker, "runc", "runsc")
    room = start(broker, runtime="runsc", hosts=["api.example.org"])

    proxy = fake_docker.live[f"oa-room-{room}-proxy"]
    assert fake_docker.live[f"oa-room-{room}"].kwargs["runtime"] == "runsc" and "runtime" not in proxy.kwargs


def test_a_one_shot_is_told_its_runtime_too(broker, fake_docker):
    fake_docker.run = lambda box: (0, b"", b"")
    broker.run_once(OWN, 30, 100)

    (box,) = [b for b in fake_docker.created if b.kwargs["image"] == OWN.image]
    assert box.kwargs["runtime"] == "runc"


def test_the_runtime_is_in_the_audit_row(broker, journal, fake_docker):
    lists(fake_docker, "runc", "kata")
    row = journal.get(start(broker, runtime="kata"))
    assert row is not None and row.runtime == "kata"


@pytest.mark.parametrize("runtime", ["runsc", "kata"])
def test_a_runtime_the_engine_does_not_list_refuses_the_start_before_anything_is_spent(broker, fake_docker, journal, vault, runtime):
    with pytest.raises(Refused) as refused:
        start(broker, runtime=runtime)

    assert refused.value.code == "runtime_not_listed"
    assert runtime in str(refused.value) and "runc" in str(refused.value), "the refusal names what was asked and what is listed"
    assert asked_of(fake_docker) == [] and fake_docker.created == [] and fake_docker.live == {}
    assert vault.asked == [], "the ticket and the secrets are not spent on a start that cannot happen"
    assert journal.live() == [] and journal.get("0000000000000001") is None, "no audit row for a start the broker refused"
    assert [n for n in fake_docker.nets if n != "bridge"] == []


def test_the_control_runc_starts_on_the_same_engine(broker, fake_docker):
    assert start(broker, runtime="runc") and len(fake_docker.created) == 1


def test_a_runtime_is_checked_against_what_the_engine_lists_now(broker, fake_docker):
    lists(fake_docker, "runc", "runsc")
    assert start(broker, runtime="runsc")
    lists(fake_docker, "runc")                                    # the daemon was reconfigured under a running broker
    with pytest.raises(Refused) as refused:
        start(broker, runtime="runsc")
    assert refused.value.code == "runtime_not_listed"


def test_an_engine_that_lists_nothing_starts_nothing(broker, fake_docker):
    fake_docker.runtimes = {}
    with pytest.raises(Refused) as refused:
        start(broker)
    assert refused.value.code == "runtime_not_listed" and fake_docker.created == []


def test_an_engine_that_cannot_answer_is_an_engine_error_and_leaves_no_row(broker, fake_docker, journal):
    fake_docker.up = False
    with pytest.raises(EngineError):
        start(broker)
    assert journal.get("0000000000000001") is None


def test_a_one_shot_with_an_unlisted_runtime_is_refused_the_same_way(broker, fake_docker, journal):
    with pytest.raises(Refused) as refused:
        broker.run_once(replace(OWN, runtime="runsc"), 30, 100)
    assert refused.value.code == "runtime_not_listed"
    assert asked_of(fake_docker) == [] and journal.live() == [] and journal.get("0000000000000001") is None


@pytest.mark.parametrize("runtime", ["nvidia", "RUNC", "", "runc --privileged"])
def test_a_spec_built_in_code_with_a_runtime_outside_the_vocabulary_is_refused_whoever_built_it(
        broker, fake_docker, journal, runtime):
    """`parse` is not the only way to a RoomSpec: the broker's own one-shots are built in code, and the engine would pass the name on."""
    with pytest.raises(Refused) as own:
        broker.run_once(replace(OWN, runtime=runtime), 30, 100)
    assert own.value.code == "runtime_unknown"
    with pytest.raises(Refused) as plugin:
        Policy().check(RoomSpec(command=("true",), plugin=PLUGIN, workload=DIGEST, spec_digest=DIGEST,
                                                      runtime=runtime))
    assert plugin.value.code == "runtime_unknown"
    assert asked_of(fake_docker) == [] and journal.live() == []


@pytest.fixture
def client(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("agent", 50000))


def test_healthz_lists_the_runtimes_a_room_may_ask_for_here(client, fake_docker):
    assert client.get("/healthz").json() == {"ok": True, "engine": True, "runtimes": ["runc"]}
    lists(fake_docker, "kata", "runc", "runsc")
    assert client.get("/healthz").json()["runtimes"] == ["runc", "runsc", "kata"]


def test_healthz_leaves_out_what_the_engine_lists_that_no_spec_may_name(client, fake_docker):
    lists(fake_docker, "io.containerd.runc.v2", "runc", "nvidia", "runsc")
    assert client.get("/healthz").json()["runtimes"] == ["runc", "runsc"]


def test_healthz_lists_none_when_the_engine_does_not_answer(client, fake_docker):
    fake_docker.up = False
    assert client.get("/healthz").json() == {"ok": True, "engine": False, "runtimes": []}


def test_an_unlisted_runtime_over_the_route_is_a_403_with_the_code_and_the_engine_is_not_asked(client, fake_docker):
    reply = client.post("/v1/rooms", json=derived(runtime="runsc"), headers=HEADERS)
    assert (reply.status_code, reply.json()["error"]["code"]) == (403, "runtime_not_listed")
    assert asked_of(fake_docker) == []
    bad = client.post("/v1/rooms", json={**derived(), "runtime": "nvidia"}, headers=HEADERS)
    assert (bad.status_code, bad.json()["error"]["code"]) == (400, "bad_spec")


def test_the_rooms_record_names_its_runtime(client, fake_docker):
    lists(fake_docker, "runc", "runsc")
    room = client.post("/v1/rooms", json=derived(runtime="runsc"), headers=HEADERS).json()["room"]
    assert client.get(f"/v1/rooms/{room}").json()["runtime"] == "runsc"
    assert [r["runtime"] for r in client.get("/v1/rooms").json()["rooms"]] == ["runsc"]
