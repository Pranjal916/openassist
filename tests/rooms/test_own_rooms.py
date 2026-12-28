"""A room of the broker's own: a one-shot it runs for itself, such as the room that locks a package closure."""

from __future__ import annotations


import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.app.broker import ROOM_MAX_AGE_S, START_GRACE_S
from core.rooms.domain.grants import Grants
from core.workload.spec import Refused, Mount, RoomSpec
from core.rooms.ports import EngineError
from tests.rooms.conftest import acl_of

HOSTS = ("files.pythonhosted.org", "pypi.org")
IMAGE = "registry.example/lock-tool@sha256:" + "c" * 64


def own(**change):
    return RoomSpec(**{"image": IMAGE, "command": ("tool", "--once", "pin==1"), "hosts": HOSTS, "env": {"MODE": "lock"}, **change})


def says(code=0, out=b"", err=b""):
    return lambda box: (code, out, err)


def _nothing_left(fake_docker, journal):
    assert fake_docker.live == {} and [n for n in fake_docker.nets if n != "bridge"] == []
    assert journal.live() == []


@pytest.mark.parametrize(("change", "code"), [
    ({"plugin": "time", "workload": "a" * 64, "spec_digest": "b" * 64}, "own_names_plugin"),
    ({"mounts": (Mount("/srv/declared", "/data"),)}, "own_has_mounts"),
    ({"secret_names": ("token",)}, "own_has_secrets"),
    ({"image": ""}, "own_image_required"),
    ({"image": "registry.example/lock-tool:latest"}, "own_image_unpinned"),
    ({"image": "registry.example/lock-tool"}, "own_image_unpinned"),
    ({"image": "registry.example/lock-tool@sha256:abc"}, "own_image_unpinned"),
    ({"image": "registry.example/lock-tool@sha256:" + "C" * 64}, "own_image_unpinned"),
    ({"image": "registry.example/lock-tool@sha256:" + "c" * 64 + "x"}, "own_image_unpinned"),
    ({"image": "registry.example/lock-tool@sha512:" + "c" * 128}, "own_image_unpinned"),
    ({"command": ()}, "own_command_required"),
    ({"privileged": True}, "privileged"),
    ({"cap_add": ("NET_ADMIN",)}, "capability_add"),
    ({"network": "host"}, "host_network"),
    ({"network": "bridge"}, "network_not_allowed"),
    ({"hosts": ("10.0.0.1",)}, "private_host"),
    ({"hosts": ("8.8.8.8",)}, "host_syntax"),
    ({"hosts": ("internal.corp.local",)}, "private_host"),
    ({"hosts": ("*.pythonhosted.org",)}, "host_syntax"),
])
def test_a_one_shot_is_policy_checked_before_the_engine_or_the_journal_is_asked(broker, fake_docker, journal, change, code):
    with pytest.raises(Refused) as refused:
        broker.run_once(own(**change), 30, 1000)
    assert refused.value.code == code
    assert fake_docker.events == [] and journal.live() == []


def test_a_one_shot_reaches_the_hosts_it_names_alone_under_every_room_wall(broker, fake_docker):
    fake_docker.run = says()
    broker.run_once(own(), 30, 1000)

    box = next(b for b in fake_docker.created if b.kwargs["image"] == IMAGE)
    assert acl_of(fake_docker) == list(HOSTS)
    assert box.kwargs["command"] == ["tool", "--once", "pin==1"] and box.kwargs["mounts"] == []
    assert box.kwargs["user"] == "65520:65520" and box.kwargs["cap_drop"] == ["ALL"] and box.kwargs["read_only"] is True
    assert box.kwargs["network"].startswith("oa-room-") and "network_mode" not in box.kwargs
    assert box.kwargs["environment"]["HTTPS_PROXY"].endswith("-proxy:4750") and box.kwargs["environment"]["MODE"] == "lock"


def test_a_one_shot_with_no_hosts_has_no_network(broker, fake_docker):
    fake_docker.run = says()
    broker.run_once(own(hosts=()), 30, 1000)
    assert next(iter(fake_docker.created)).kwargs["network_mode"] == "none"


def test_the_audit_row_is_open_while_it_runs_and_closed_with_the_exit_code(broker, fake_docker, journal):
    seen = []

    def run(box):
        seen.append([(r.room, r.image, r.hosts, r.plugin, r.trace, r.secrets, r.mounts) for r in journal.live()])
        return 7, b"", b""

    fake_docker.run = run
    result = broker.run_once(own(), 30, 1000)

    assert seen == [[("0000000000000001", IMAGE, HOSTS, "", "", (), ())]]
    row = journal.get("0000000000000001")
    assert (row.exit_code, row.stopped is not None, result.exit_code) == (7, True, 7)
    _nothing_left(fake_docker, journal)


def test_the_sweep_does_not_take_a_running_one_shot_for_an_orphan(broker, fake_docker):
    kept = []

    def run(box):
        broker.sweep()
        kept.append(box.name in fake_docker.live)
        return 0, b"", b""

    fake_docker.run = run
    broker.run_once(own(), 30, 1000)
    assert kept == [True]


def test_a_one_shot_running_past_the_start_grace_but_inside_its_own_timeout_survives_a_sweep(broker, fake_docker, clock):
    """A lock room may run for minutes and has no session to be idle in."""
    swept, kept = [], []

    def run(box):
        clock.now += START_GRACE_S + 1
        swept.append(broker.sweep())
        kept.append(box.name in fake_docker.live)
        return 0, b"", b""

    fake_docker.run = run
    broker.run_once(own(), 300, 1000)
    assert swept == [[]] and kept == [True]


def test_stdout_is_cut_at_the_limit_and_stderr_comes_back(broker, fake_docker):
    fake_docker.run = says(0, b"x" * 500, b"warning: one\nlast line\n")
    result = broker.run_once(own(), 30, 100)
    assert (result.exit_code, result.stdout, result.stderr) == (0, b"x" * 100, b"warning: one\nlast line\n")


def test_a_one_shot_that_exits_non_zero_returns_its_exit_code_for_the_caller_to_judge(broker, fake_docker, journal):
    fake_docker.run = says(2, b"", b"No solution found")
    assert broker.run_once(own(), 30, 100).exit_code == 2
    _nothing_left(fake_docker, journal)


def test_a_one_shot_that_never_finishes_is_an_engine_error_and_is_removed(broker, fake_docker, journal):
    fake_docker.run = None
    with pytest.raises(EngineError, match="did not finish"):
        broker.run_once(own(), 30, 100)
    _nothing_left(fake_docker, journal)
    assert journal.get("0000000000000001").stopped is not None


@pytest.mark.parametrize("fail", ["start", "logs"])
def test_an_engine_failure_leaves_no_room_and_no_open_row(broker, fake_docker, journal, fail):
    fake_docker.run = says()
    if fail == "start":
        fake_docker.refuse_start = True
    else:
        fake_docker.logs_error = "cannot read logs"
    with pytest.raises(EngineError):
        broker.run_once(own(), 30, 100)
    _nothing_left(fake_docker, journal)


def test_an_image_pinned_by_digest_passes_with_a_tag_beside_it_or_without(broker, fake_docker):
    fake_docker.run = says()
    for image in (IMAGE, "ghcr.io/astral-sh/uv:python3.13-trixie-slim@sha256:" + "c" * 64):
        assert broker.run_once(own(image=image), 30, 100).exit_code == 0


ROOM = "0000000000000001"


def _agent(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("agent", 50000))


def test_the_agent_cannot_see_or_stop_a_room_of_the_brokers_own(broker, images, fake_docker, journal):
    agent, seen = _agent(broker, images), {}

    def run(box):
        seen["listed"] = agent.get("/v1/rooms").json()
        seen["stopped"] = agent.delete(f"/v1/rooms/{ROOM}")
        seen["kept"] = (box.name in fake_docker.live, journal.get(ROOM).stopped)
        return 0, b"", b""

    fake_docker.run = run
    broker.run_once(own(), 30, 100)

    assert seen["listed"] == {"rooms": []}
    assert (seen["stopped"].status_code, seen["stopped"].json()["error"]["code"]) == (403, "own_room")
    assert seen["kept"] == (True, None)
    _nothing_left(fake_docker, journal)


def test_the_sweep_still_stops_a_one_shot_that_outlives_the_age_cap(broker, fake_docker, journal, clock):
    swept = []

    def run(box):
        clock.now += ROOM_MAX_AGE_S + 1
        swept.append((broker.sweep(), box.name in fake_docker.live))
        return 0, b"", b""

    fake_docker.run = run
    with pytest.raises(EngineError):         # the room was taken from under the caller, which is told so
        broker.run_once(own(), 30, 100)
    assert swept == [([ROOM], False)]
    _nothing_left(fake_docker, journal)
