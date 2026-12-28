"""A start that fails leaves nothing behind, whatever failed."""

from __future__ import annotations

import pytest

from core.rooms.adapters import engine as engine_mod
from core.rooms.adapters.engine import DockerEngine
from core.workload import layout
from core.workload.spec import RoomSpec
from core.rooms.ports import EngineError
from tests.rooms.conftest import IMAGE, OWNER

ROOM = "00000000000000aa"
SPEC = RoomSpec(image=IMAGE, command=("sleep", "1"), hosts=("example.org",))
WITH_FILES = layout.Delivery((layout.File("/tmp/creds/a.json", "x"), layout.File("/run/secrets/pat", "y")), (("PAT", "/run/secrets/pat"),))


def nothing_left(fake_docker) -> bool:
    return fake_docker.live == {} and list(fake_docker.nets) == ["bridge"] and fake_docker.volumes == set()


def test_a_start_that_raises_something_other_than_an_engine_error_leaves_nothing_behind(fake_docker, monkeypatch):
    engine = DockerEngine(client=fake_docker, owner=OWNER)

    def boom(*_a, **_k):
        raise TypeError("boom")

    monkeypatch.setattr(engine_mod, "room_arguments", boom)
    with pytest.raises(TypeError):
        engine.start(ROOM, SPEC)
    assert nothing_left(fake_docker)


def test_bad_input_is_found_before_a_network_or_a_proxy_is_made(fake_docker, monkeypatch):
    def boom(*_a, **_k):
        raise TypeError("boom")

    monkeypatch.setattr(engine_mod, "room_arguments", boom)
    with pytest.raises(TypeError):
        DockerEngine(client=fake_docker, owner=OWNER).start(ROOM, SPEC)
    assert fake_docker.events == [], "something was made before the arguments of the room were built"


@pytest.mark.parametrize("failure", [TypeError("a bug"), ValueError("bad"), RuntimeError("x"), KeyboardInterrupt()],
                         ids=["TypeError", "ValueError", "RuntimeError", "KeyboardInterrupt"])
def test_an_upload_that_raises_after_the_room_started_removes_the_room_its_proxy_its_network_and_its_volumes(fake_docker, monkeypatch, failure):
    def raises(*_a, **_k):
        raise failure

    monkeypatch.setattr(engine_mod, "uploads", raises)
    with pytest.raises(type(failure)):
        DockerEngine(client=fake_docker, owner=OWNER).start(ROOM, SPEC, WITH_FILES)
    assert nothing_left(fake_docker)
    assert "container.start oa-room-" + ROOM in fake_docker.events, "the failure was meant to come after the room started"


@pytest.mark.parametrize("event", ["network.create oa-room-" + ROOM, "container.create oa-room-" + ROOM + "-proxy", "container.start oa-room-" + ROOM + "-proxy",
                                   "container.create oa-room-" + ROOM, "container.start oa-room-" + ROOM])
def test_an_interrupt_at_any_step_leaves_nothing_and_is_not_turned_into_an_engine_error(fake_docker, event):
    def interrupt(*_a, **_k):
        raise KeyboardInterrupt

    original = fake_docker.note

    def note(seen: str) -> None:
        original(seen)
        if seen == event:
            interrupt()

    fake_docker.note = note
    with pytest.raises(KeyboardInterrupt):
        DockerEngine(client=fake_docker, owner=OWNER).start(ROOM, SPEC, WITH_FILES)
    fake_docker.note = original
    assert nothing_left(fake_docker)


def test_an_engine_error_is_still_an_engine_error_with_nothing_left_and_no_value_in_it(fake_docker):
    fake_docker.refuse_upload = "upload refused y"
    with pytest.raises(EngineError) as failed:
        DockerEngine(client=fake_docker, owner=OWNER).start(ROOM, SPEC, WITH_FILES)
    assert "upload refused" not in str(failed.value) and failed.value.__cause__ is None
    assert nothing_left(fake_docker)


def test_an_attach_closes_the_engines_response_with_the_socket_it_hands_over():
    """docker-py's attach socket holds its HTTP response, which holds the socket."""
    import gc
    import http.client
    import os
    import socket
    import sys
    from types import SimpleNamespace

    ours, theirs = socket.socketpair()
    response = http.client.HTTPResponse(ours)
    sock = response.fp.raw
    sock._response = SimpleNamespace(raw=SimpleNamespace(_fp=response), close=response.close)    # as `_get_raw_response_socket` keeps it
    del ours, response
    held = [sock]
    box = SimpleNamespace(attach_socket=lambda params: held.pop())
    engine = DockerEngine(client=SimpleNamespace(containers=SimpleNamespace(get=lambda name: box)), owner=OWNER)
    del sock
    ignored, hook = [], sys.unraisablehook
    sys.unraisablehook = ignored.append
    try:
        os.close(engine.attach(ROOM))
        del engine
        gc.collect()
    finally:
        sys.unraisablehook = hook
        theirs.close()
    assert [str(found.exc_value) for found in ignored] == []
