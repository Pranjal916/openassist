"""A pull or build keeps a bounded tail of the engine's own events per request id, escape codes stripped, readable by the console alone."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import Grants
from core.rooms.domain.image import parse
from core.rooms.domain.progress import MAX_BYTES, MAX_LINES, Progress, built_id, error_of
from core.rooms.ports import EngineError
from tests.rooms.conftest import OCI, PYPI

LAYER = "a1b2c3d4e5f6"


def test_the_tail_keeps_the_newest_lines_within_its_count_and_its_bytes():
    seen = Progress()
    for n in range(MAX_LINES + 50):
        seen.line(f"line {n}")
    read = seen.read()
    assert read["lines"] == MAX_LINES + 50 and read["tail"].splitlines()[-1] == f"line {MAX_LINES + 49}"
    assert len(read["tail"].splitlines()) == MAX_LINES
    for _ in range(400):
        seen.line("x" * 200)
    assert len(seen.read()["tail"].encode()) <= MAX_BYTES


def test_a_pulls_layers_make_a_percent_and_one_line_per_status_change():
    seen = Progress()
    for current in (0, 50, 100):
        seen.feed({"status": "Downloading", "id": LAYER, "progressDetail": {"current": current, "total": 200}})
    seen.feed({"status": "Downloading", "id": "other", "progressDetail": {"current": 100, "total": 200}})
    read = seen.read()
    assert read["percent"] == 50 and read["bytes"] == 200
    assert read["tail"].splitlines() == [f"{LAYER}: Downloading", "other: Downloading"], "a hundred ticks are one line"
    seen.feed({"status": "Download complete", "id": LAYER})
    assert seen.read()["percent"] == 75


def test_a_builds_step_lines_say_which_step_and_escape_codes_and_markup_stay_text():
    seen = Progress()
    seen.feed({"stream": "Step 4/7 : RUN npm ci --ignore-scripts\n"})
    seen.feed({"stream": "\x1b[32madded 212 packages\x1b[0m <b>in</b> 31s\n"})
    read = seen.read()
    assert read["step"] == [4, 7] and read["percent"] is None
    assert read["tail"].splitlines()[-1] == "added 212 packages <b>in</b> 31s"


def test_the_engines_events_name_the_image_and_the_failure():
    assert built_id({"aux": {"ID": "sha256:" + "f" * 64}}) == "sha256:" + "f" * 64
    assert built_id({"stream": "Successfully built 0123456789ab\n"}) == "0123456789ab"
    assert built_id({"stream": "Step 1/2"}) is None and error_of({"stream": "ok"}) is None
    assert error_of({"error": "npm ERR! 404"}) == "npm ERR! 404"


def test_a_pull_streams_into_its_requests_progress(images, fake_docker):
    fake_docker.pull_events = [{"status": "Downloading", "id": LAYER, "progressDetail": {"current": 30, "total": 60}},
                               {"status": "Pull complete", "id": LAYER}]
    images.create(OCI)
    read = images.progress(parse(OCI).id)
    assert read["done"] and not read["failed"] and read["percent"] == 100 and f"{LAYER}: Pull complete" in read["tail"]
    assert images.progress("0" * 64) is None


def test_a_build_that_fails_raises_as_before_and_keeps_its_last_lines(images, fake_docker):
    fake_docker.build_events = [{"stream": "Step 3/7 : RUN pip install --require-hashes -r requirements.txt\n"},
                                {"stream": "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES\n"}]
    fake_docker.build_error = "pip could not find a matching hash"
    with pytest.raises(EngineError, match="matching hash"):
        images.create(PYPI)
    read = images.progress(parse(PYPI).id)
    assert read["failed"] and read["step"] == [3, 7]
    assert read["tail"].splitlines()[-2:] == ["ERROR: THESE PACKAGES DO NOT MATCH THE HASHES", "pip could not find a matching hash"]


def test_a_build_is_given_nothing_but_its_base(images, fake_docker):
    images.create(PYPI)
    (build,) = fake_docker.builds
    assert set(build["buildargs"]) == {"BASE"}


def test_the_route_answers_the_console_its_progress_and_a_404_for_a_request_it_has_not_seen(broker, images, fake_docker):
    console = TestClient(create_app(broker, images, Grants()), client=("console", 50000))
    assert console.post("/v1/images", json=OCI).status_code == 201
    got = console.get(f"/v1/images/progress/{parse(OCI).id}")
    assert got.status_code == 200 and got.json()["done"] is True
    missing = console.get(f"/v1/images/progress/{'0' * 64}")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "no_such_request"
