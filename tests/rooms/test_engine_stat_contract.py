"""The engine's stat of a path in an image goes through docker-py names it does not own."""

from __future__ import annotations

import base64
import inspect
import json
from types import SimpleNamespace

import docker
import pytest
import requests
from docker.errors import APIError, DockerException, NotFound
from requests.adapters import BaseAdapter

from core.rooms.adapters.engine import _stat

STAT = {"name": "sh", "size": 4, "mode": 134218239, "mtime": "2025-02-04T13:14:42Z", "linkTarget": "/usr/bin/dash"}


class Transport(BaseAdapter):
    """What answers a request the client makes: the status and headers to send back, and the requests it saw."""

    def __init__(self, status: int = 200, headers: dict[str, str] | None = None) -> None:
        super().__init__()
        self.status, self.headers, self.seen = status, headers or {}, []

    def send(self, request, **kwargs):
        self.seen.append((request, kwargs))
        reply = requests.Response()
        reply.status_code, reply.headers, reply.request, reply.url = self.status, requests.structures.CaseInsensitiveDict(self.headers), request, request.url
        return reply

    def close(self) -> None:
        pass


def client(transport: Transport) -> docker.APIClient:
    """A real client that never connects: its version is given, and every request goes to `transport`."""
    api = docker.APIClient(base_url="unix:///nonexistent/docker.sock", version="1.41")
    api.mount("http+docker://", transport)
    return api


def header(found: dict) -> dict[str, str]:
    return {"X-Docker-Container-Path-Stat": base64.b64encode(json.dumps(found).encode()).decode()}


def test_the_names_the_stat_uses_are_there_with_the_arguments_it_gives_them():
    api = docker.APIClient(base_url="unix:///nonexistent/docker.sock", version="1.41")

    inspect.signature(api._url).bind("/containers/{0}/archive", "abc")
    inspect.signature(api._raise_for_status).bind(requests.Response())
    inspect.signature(api.head).bind("http://x", params={"path": "/bin/sh"}, timeout=30)
    assert api._url("/containers/{0}/archive", "abc").endswith("/containers/abc/archive")
    assert docker.utils.decode_json_header(header(STAT)["X-Docker-Container-Path-Stat"]) == STAT


def test_a_stat_is_one_head_of_the_archive_route_with_the_path_and_the_header_is_decoded():
    transport = Transport(200, header(STAT))

    found = _stat(client(transport), SimpleNamespace(id="abc"), "/bin/sh")

    assert found == STAT
    ((request, kwargs),) = transport.seen
    assert request.method == "HEAD" and request.url.endswith("/containers/abc/archive?path=%2Fbin%2Fsh"), request.url
    assert kwargs["timeout"] and not kwargs.get("stream")


def test_a_path_the_image_has_not_is_none_and_every_other_answer_is_an_engine_failure():
    assert _stat(client(Transport(404)), SimpleNamespace(id="abc"), "/nope") is None
    with pytest.raises(APIError):
        _stat(client(Transport(500)), SimpleNamespace(id="abc"), "/bin/sh/x")
    with pytest.raises(DockerException, match="no stat"):
        _stat(client(Transport(200)), SimpleNamespace(id="abc"), "/bin/sh")


def test_the_clients_status_check_turns_a_404_into_the_not_found_the_callers_catch():
    api = docker.APIClient(base_url="unix:///nonexistent/docker.sock", version="1.41")
    reply = requests.Response()
    reply.status_code, reply.url = 404, "http://x/containers/abc/archive"

    with pytest.raises(NotFound):
        api._raise_for_status(reply)
