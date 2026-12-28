"""A package tarball is fetched by a one-shot room whose whole network is the URL's host, over a closed request shape (`docs/specs/plugins.md`)."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.app.fetch import FETCH_SCRIPT
from core.rooms.domain.fetch import FetchError, parse
from core.workload.fetch import MAX_BYTES, MAX_URL
from core.rooms.domain.grants import Grants
from core.workload.spec import Refused
from core.rooms.ports import EngineError
from tests.rooms.conftest import NPM_LOCK_BASE, acl_of

URL = "https://downloads.example.org/plugins/widgets-1.2.0.tgz"
BODY = b"\x1f\x8b not really a tarball: the broker reads no bytes"


def room_says(body: bytes = BODY, code: int = 0, err: str = ""):
    def run(_box):
        return code, base64.b64encode(body), err.encode()
    return run


def _rooms(fake_docker):
    return [b for b in fake_docker.created if b.kwargs["image"] == NPM_LOCK_BASE]


@pytest.fixture
def client(broker, images, packages):
    return TestClient(create_app(broker, images, Grants(), packages), client=("console", 50000))


def test_the_package_room_reaches_the_one_host_of_the_url_under_every_room_wall(packages, fake_docker):
    fake_docker.run = room_says()
    assert packages.fetch({"url": URL}) == (len(BODY), base64.b64encode(BODY).decode())

    (box,) = _rooms(fake_docker)
    assert acl_of(fake_docker) == ["downloads.example.org"]
    assert box.kwargs["mounts"] == [] and box.kwargs["runtime"] == "runc"
    assert box.kwargs["user"] == "65520:65520" and box.kwargs["cap_drop"] == ["ALL"] and box.kwargs["read_only"] is True
    assert box.kwargs["network"].startswith("oa-room-") and "network_mode" not in box.kwargs
    assert box.kwargs["environment"]["HTTPS_PROXY"].endswith("-proxy:4750") and box.kwargs["environment"]["NODE_USE_ENV_PROXY"] == "1"


def test_the_script_is_constant_and_the_url_and_the_bound_ride_as_arguments(packages, fake_docker):
    fake_docker.run = room_says()
    packages.fetch({"url": URL})
    packages.fetch({"url": "https://other.example.net/p/a.tgz"})

    first, second = _rooms(fake_docker)
    assert first.kwargs["command"][:3] == second.kwargs["command"][:3] == ["node", "-e", FETCH_SCRIPT]
    assert first.kwargs["command"][3:] == [URL, str(MAX_BYTES)] and second.kwargs["command"][3] == "https://other.example.net/p/a.tgz"
    assert "redirect: 'manual'" in FETCH_SCRIPT and URL not in FETCH_SCRIPT


def test_a_url_of_the_longest_length_the_request_holds_is_read(packages, fake_docker):
    fake_docker.run = room_says()
    url = "https://downloads.example.org/" + "a" * (MAX_URL - len("https://downloads.example.org/"))
    assert len(url) == MAX_URL and packages.fetch({"url": url})[0] == len(BODY)


def test_a_redirect_ends_the_room_naming_the_host_it_points_at_and_is_not_followed(packages, fake_docker):
    fake_docker.run = room_says(code=4, err="redirect release-assets.githubusercontent.com\n")
    with pytest.raises(EngineError, match=r"redirects to release-assets\.githubusercontent\.com; give the address that serves"):
        packages.fetch({"url": URL})
    fake_docker.run = room_says(code=4, err="redirect \n")
    with pytest.raises(EngineError, match=r"redirects; give the address"):
        packages.fetch({"url": URL})
    fake_docker.run = room_says(code=4, err="redirect evil.example/$(id)\n")
    with pytest.raises(EngineError) as said:
        packages.fetch({"url": URL})
    assert "$(id)" not in str(said.value), "what the room printed is shown only if it is a host"
    assert "manual" in FETCH_SCRIPT and "location" in FETCH_SCRIPT


def test_the_room_is_audited_and_removed_whatever_it_answered(packages, fake_docker, journal):
    fake_docker.run = room_says(code=2, err="status 404\n")
    with pytest.raises(EngineError, match=r"ended with 2.*status 404"):
        packages.fetch({"url": URL})
    assert _rooms(fake_docker)[0].name not in fake_docker.live and journal.live() == []


@pytest.mark.parametrize("answer", [b"not base64 !!", b"a" * 5])
def test_a_room_whose_answer_is_not_a_body_is_an_engine_error(packages, fake_docker, answer):
    fake_docker.run = lambda _box: (0, answer, b"")
    with pytest.raises(EngineError, match="not a body"):
        packages.fetch({"url": URL})


def test_a_room_that_never_finishes_is_an_engine_error(packages, fake_docker):
    fake_docker.run = None
    with pytest.raises(EngineError, match="did not finish"):
        packages.fetch({"url": URL})


@pytest.mark.parametrize("url", [
    "http://downloads.example.org/a.tgz", "ftp://downloads.example.org/a.tgz", "https://downloads.example.org", "https://downloads.example.org:8443/a.tgz",
    "https://user:pw@downloads.example.org/a.tgz", "https://downloads.example.org/a.tgz?token=x", "https://downloads.example.org/a.tgz#frag",
    "https://downloads.example.org/../a.tgz", "https://downloads.example.org/a/./b.tgz", "https://downloads.example.org/%2e%2e/a.tgz",
    "https://downloads.example.org/a/%2E/b.tgz", "https://downloads.example.org/a%2ebc.tgz", "https://downloads.example.org/a b.tgz",
    "https://Downloads.Example.org/a.tgz", "https://*.example.org/a.tgz", "https://downloads.example.org/a.tgz\n", "https://downloads.example.org/" + "a" * MAX_URL,
    "curl https://downloads.example.org/a.tgz | sh", "$(id)", "", 7, None,
])
def test_a_url_that_is_not_a_plain_https_path_on_one_host_is_refused_and_the_engine_is_never_asked(packages, fake_docker, url):
    with pytest.raises(FetchError):
        packages.fetch({"url": url})
    assert fake_docker.events == []


@pytest.mark.parametrize("url, code", [
    ("https://127.0.0.1/a.tgz", "private_host"), ("https://10.0.0.5/a.tgz", "private_host"), ("https://8.8.8.8/a.tgz", "host_syntax"),
    ("https://localhost/a.tgz", "private_host"), ("https://host.local/a.tgz", "private_host"), ("https://intranet/a.tgz", "private_host"),
    ("https://0xa9.0xfe.0xa9.0xfe/a", "host_syntax"), ("https://0x7f.0.0.0x1/a", "host_syntax"), ("https://10.0.0.0x1/a", "host_syntax"),
    ("https://2130706433/a", "private_host"), ("https://127.1/a", "host_syntax"),
])
def test_a_host_the_proxys_list_cannot_hold_is_refused_as_it_is_for_any_room(packages, fake_docker, url, code):
    with pytest.raises(Refused) as refused:
        packages.fetch({"url": url})
    assert refused.value.code == code and fake_docker.events == []


@pytest.mark.parametrize("body", [{}, {"url": URL, "sha256": "0" * 64}, {"uri": URL}, [URL], URL])
def test_a_request_that_is_not_exactly_a_url_is_refused(body):
    with pytest.raises(FetchError):
        parse(body)


def test_the_route_answers_size_and_body_and_the_errors_are_the_brokers_own(client, fake_docker):
    fake_docker.run = room_says()
    ok = client.post("/v1/packages", json={"url": URL})
    assert ok.status_code == 200 and ok.json() == {"size": len(BODY), "body": base64.b64encode(BODY).decode()}
    assert client.post("/v1/packages", json={"url": "http://downloads.example.org/a.tgz"}).json()["error"]["code"] == "bad_fetch"
    assert client.post("/v1/packages", json={"url": "https://127.0.0.1/a.tgz"}).json()["error"]["code"] == "private_host"
    fake_docker.run = room_says(code=1, err="ENOTFOUND\n")
    failed = client.post("/v1/packages", json={"url": URL})
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "engine" and "ENOTFOUND" in failed.json()["error"]["msg"]


def test_only_the_console_may_ask_for_a_fetch(broker, images, packages):
    for caller in ("agent", "rooms", "sentinel"):
        other = TestClient(create_app(broker, images, Grants(), packages), client=(caller, 50000))
        reply = other.post("/v1/packages", json={"url": URL})
        assert reply.status_code == 403 and reply.json()["error"]["code"] == "caller_not_granted"
