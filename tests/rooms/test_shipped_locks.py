"""A checked pypi entry ships the lock its closure was reviewed as (`config/plugins/locks/<request id>.lock`), and the broker installs from it without resolving anything."""

from __future__ import annotations

import json
import re

import pytest

from core.workload import catalog
from core.rooms.adapters.engine import DockerEngine
from core.rooms.app.images import LOCK_SCRIPT, Images
from core.rooms.domain.image import ImageRequest, parse, parse_bases, request_id
from core.rooms.domain.lock import check
from core.workload.spec import Refused
from tests.rooms.conftest import GATE_IMAGE, OWNER, PYPI, REPO, lock_room_says, the_lock
from tests.rooms.test_lock_room import PINS, _lock_rooms

PLUGINS = REPO / "config" / "plugins"
LOCKS = PLUGINS / "locks"


def _pypi_entries() -> list[ImageRequest]:
    listed = catalog.read(PLUGINS / "checked")["plugins"]
    found = [parse(server["image"]) for entry in listed for server in entry["block"]["servers"].values() if server["image"]["kind"] == "pypi"]
    assert found, "the checked list ships a pypi entry"
    return found


@pytest.mark.parametrize("request_", _pypi_entries(), ids=lambda r: r.ref)
def test_every_checked_pypi_entry_ships_a_lock_the_broker_accepts_and_that_holds_its_pins(request_):
    bases = parse_bases(json.loads((PLUGINS / "bases.json").read_text()))
    shipped = LOCKS / f"{request_.id}.lock"
    assert shipped.is_file(), (f"{request_.ref} has no lock: write one at config/plugins/locks/{request_.id}.lock, from "
                              f"`printf '%s\\n' {' '.join(request_.pins)} | {LOCK_SCRIPT.split('| ', 1)[1]} --exclude-newer <review date>`")
    text = shipped.read_text()
    lock = check(text, request_.pins, bases.pypi.hosts)
    assert lock.packages > len(request_.pins)
    head = text.split("\n")[:2]
    assert head[0] == f"# python {bases.pypi.python}", "the lock was resolved for the interpreter the base builds on, which a base bump must notice"
    assert re.fullmatch(r"# exclude-newer \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", head[1]), "the review date it was resolved at is recorded beside it"


def test_a_lock_no_entry_names_is_a_lock_of_a_pin_that_moved():
    named = {f"{request.id}.lock" for request in _pypi_entries()}
    assert {path.name for path in LOCKS.glob("*")} == named


@pytest.fixture
def shipped(broker, fake_docker, journal, bases):
    """Images over a shipped lock for `PYPI`, and the lock room's own answer to compare it with."""
    templates = {kind: (PLUGINS / f"{kind}.Dockerfile").read_bytes() for kind in ("pypi", "npm")}
    held = {request_id("workspace-mcp==2.2.1", ["pysocks==1.7.1"]): "# python 3.13\n" + the_lock(PINS, "vetted-lib==1.0.0")}
    fake_docker.run = lock_room_says(the_lock(PINS, "newer-lib==2.0.0"))
    return Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, templates, journal, locks=held.get), fake_docker


def test_a_request_with_a_shipped_lock_is_built_from_it_and_no_lock_room_runs(shipped):
    images, docker = shipped
    made = images.create(PYPI)

    assert _lock_rooms(docker) == []
    (build,) = docker.builds
    assert build["files"]["lock"] == ("# python 3.13\n" + the_lock(PINS, "vetted-lib==1.0.0")).encode()
    assert made.lock


def test_a_request_with_no_shipped_lock_still_resolves_in_the_lock_room(shipped):
    images, docker = shipped
    docker.run = lock_room_says()
    images.create({"kind": "pypi", "ref": "other-package==9.9.9"})

    assert len(_lock_rooms(docker)) == 1


def test_a_shipped_lock_that_does_not_hold_the_pins_is_refused_not_replaced_by_a_resolution(broker, fake_docker, journal, bases):
    templates = {"pypi": (PLUGINS / "pypi.Dockerfile").read_bytes()}
    held = {request_id("workspace-mcp==2.2.1", ["pysocks==1.7.1"]): "# python 3.13\n" + the_lock(["workspace-mcp==2.2.1"], "vetted-lib==1.0.0")}
    images = Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, templates, journal, locks=held.get)

    with pytest.raises(Refused) as refused:
        images.create(PYPI)
    assert refused.value.code == "lock_missing_pin" and _lock_rooms(fake_docker) == []


@pytest.mark.parametrize("opening", ["# python 3.12\n", "", "# python 3.130\n"], ids=["another python", "no header", "a prefix of the base's"])
def test_a_shipped_lock_made_for_another_python_than_the_base_is_refused_and_no_lock_room_replaces_it(broker, fake_docker, journal, bases, opening):
    """A base bump (`bases.json`) must not install a closure resolved for the old interpreter, nor quietly resolve a new one: it waits for a reviewed lock."""
    templates = {"pypi": (PLUGINS / "pypi.Dockerfile").read_bytes()}
    held = {request_id("workspace-mcp==2.2.1", ["pysocks==1.7.1"]): opening + the_lock(PINS, "vetted-lib==1.0.0")}
    images = Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, templates, journal, locks=held.get)

    with pytest.raises(Refused) as refused:
        images.create(PYPI)

    assert refused.value.code == "lock_stale" and "Python 3.13" in str(refused.value) and _lock_rooms(fake_docker) == [] and fake_docker.builds == []

