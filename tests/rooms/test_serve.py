"""The broker as a process: what it is configured from, what it refuses to start without, and one real unix socket behind the hop gate, reached the way the agent reaches it."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from core.cli.ops import _cmd_rooms
from core.rooms.adapters.engine import SMOKESCREEN_IMAGE
from core.rooms.adapters.serve import RoomsConfigError, bases_from, engine_from, policy_from, serve
from core.sandbox.rooms import RoomsBroker, RoomsError
from core.workload.spec import parse
from core.tools import outputfilter
from core.util import hops
from tests.rooms.conftest import IMAGE, TICKET, TRACE, derived

ME = os.getuid()
BASES = bases_from()
SERVE_WITHIN_S = 60.0


def test_the_policy_is_the_engines_socket_and_the_environment_names_no_image_and_no_folder():
    """The image of a room is the plugin store's (or the checked list's) word and its folders are the plugin's declared files and the owner's settings."""
    assert policy_from({}, BASES).engine_socket == "/var/run/docker.sock"
    assert policy_from({"OPENASSIST_DOCKER_SOCKET": "/srv/engine/docker.sock"}, BASES).engine_socket == "/srv/engine/docker.sock"
    named = policy_from({"OPENASSIST_ROOMS_IMAGES": f"time={IMAGE}", "OPENASSIST_ROOMS_MOUNT_PATHS": "time=/srv/declared"}, BASES)
    assert not hasattr(named, "images") and not hasattr(named, "mount_roots")


def test_the_proxy_image_is_configuration_with_the_stacks_own_as_the_default():
    assert engine_from({}, "owner", BASES)._proxy_image == SMOKESCREEN_IMAGE
    assert engine_from({"OPENASSIST_ROOMS_PROXY_IMAGE": "dev-smokescreen:local"}, "owner", BASES)._proxy_image == (
        "dev-smokescreen:local")


def test_the_policy_and_the_engine_both_hold_the_busybox_the_shipped_bases_file_pins_for_the_gate():
    """The policy lets that image's one-shot mount the gate volume; the engine mounts the volume named for its digest and no other."""
    assert BASES.gate.image.startswith("busybox:") and policy_from({}, BASES).gate_image == BASES.gate.image
    assert engine_from({}, "owner", BASES)._gate_image == BASES.gate.image


def test_the_broker_has_no_other_way_to_be_asked_than_its_hop_socket(monkeypatch, capsys):
    monkeypatch.delenv(hops.HOP_DIR_ENV, raising=False)
    with pytest.raises(RoomsConfigError, match=hops.HOP_DIR_ENV):
        serve({}, clean=outputfilter.strip_secrets)
    assert _cmd_rooms(None) == 2
    assert "REFUSED" in capsys.readouterr().err


@pytest.mark.slow
def test_the_listed_caller_reaches_the_broker_on_its_socket_and_the_policy_answers_before_any_engine(monkeypatch):
    directory = Path(tempfile.mkdtemp(prefix="r"))
    table = directory / "uids.table"
    table.write_text(f"group 1\nservice rooms {ME}\nservice agent {ME}\nservice console {ME}\n"
                     "hop agent rooms unix\nhop console rooms unix\nhop rooms rooms unix\n")
    for key, value in {hops.HOP_DIR_ENV: str(directory), hops.TABLE_ENV: str(table),
                       "OPENASSIST_ROOMS_DIR": str(directory / "log"),
                       "OPENASSIST_DOCKER_SOCKET": str(directory / "no-engine.sock"),
                       "OPENASSIST_DATA_DIR": "/data"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(urllib.request, "_opener", urllib.request.build_opener(hops.HopHandler))
    broker = threading.Thread(target=serve, kwargs={"clean": outputfilter.strip_secrets}, daemon=True)
    broker.start()
    # The socket path appears before the broker listens; the broker is up when its health answers. The
    # wait is a deadline, not a count: a loaded machine took the old 5 s and failed.
    deadline = time.monotonic() + SERVE_WITHIN_S
    while True:
        try:
            with urllib.request.urlopen("http://rooms/healthz", timeout=5) as health:
                assert b'"engine":false' in health.read()
            break
        except urllib.error.HTTPError:
            raise
        except OSError:
            assert broker.is_alive(), "the broker thread died before it answered"
            assert deadline > time.monotonic(), "the broker never began to answer"
            time.sleep(0.05)

    driver = RoomsBroker()
    with pytest.raises(RoomsError) as refused:
        driver.start(parse({**derived(), "image": IMAGE}), TICKET, TRACE)
    assert refused.value.code == "image_named"
    with pytest.raises(RoomsError) as unticketed:
        driver.start(parse(derived()), "", "")
    assert unticketed.value.code == "ticket_required"
    # The policy has no more to say: the engine is asked what it lists before the vault is (a ticket is not spent on a start the engine
    # cannot make), and no engine answers on this socket.
    with pytest.raises(RoomsError) as engine:
        driver.start(parse(derived()), TICKET, TRACE)
    assert engine.value.code == "engine"
    assert driver.live() == []
    with urllib.request.urlopen("http://rooms/healthz", timeout=5) as health:
        assert b'"engine":false' in health.read()
