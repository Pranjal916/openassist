"""The channels service and hostd in this process, each called as the hop gate would name its caller."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

from core.channels.adapters.lender import Lender
from core.channels.service import create_app
from core.channels.ports import Channel
from core.clients import hostd as hostd_client
from hostd import server

FULL = "channels-stack-full-token-not-a-real-secret"


def lender(token: str = FULL) -> Lender:
    """hostd's entry routes, asked as the channels service's uid."""
    vault = TestClient(server.create_app(token=token), client=("channels", 0))

    def fetch(method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        got = vault.request(method, path, json=body)
        return got.status_code, got.json()
    return Lender(fetch)


def service(adapters: dict[str, Callable[[], Channel]], who: str = "console", token: str = FULL) -> TestClient:
    return TestClient(create_app(adapters, lender(token)), client=(who, 0))


def fetch_as_console(client: TestClient) -> Callable[..., dict[str, Any]]:
    """`client.fetch` over an in-process service: its answer, or `HostdRefused` as the real one raises."""
    def fetch(path: str, *, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        got = client.request(method, path, json=body)
        if got.status_code >= 400:
            raise hostd_client.HostdRefused(f"answered {got.status_code}: {got.text[:300]}", status=got.status_code,
                                            detail=got.json().get("detail"))
        return dict(got.json())
    return fetch
