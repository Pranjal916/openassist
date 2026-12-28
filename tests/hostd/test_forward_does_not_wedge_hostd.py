"""A slow step in the forwarder never stops hostd answering anything else.

MUTATION PROOF: take `run_in_threadpool` off `_admit` in `hostd/routes/forward.py` and the first test goes red.
Every blocking step (the capability check, the vault, the ledger) has to run on a worker thread: the route is a
coroutine, so a blocking call made on it runs ON the event loop and wedges every other request hostd serves,
`/healthz` included, for as long as it waits. That wedged the whole credentials process for minutes on 2026-09-23,
when the same shape lived in the chat route.
"""

from __future__ import annotations

import json
import threading

import httpx
from fastapi.testclient import TestClient

from hostd import server
from hostd.routes import forward
from tests.hostd.streamed import streamed

FULL = "full-token-not-a-real-secret"
BODY = {"model": "claude-sonnet-5-5", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}


def test_a_capability_check_that_hangs_does_not_block_healthz(tmp_path, monkeypatch):
    from core.security import vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": "sk-ant-not-a-real-key-ZZZ"})
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: streamed(httpx.Response(200, json={}))), timeout=httpx.Timeout(5.0)))

    # THE CHECK HOLDS UNTIL RELEASED, and marks its own return from the thread that ran it. In the regression that
    # thread is the event loop's, so `returned` is set before the loop can serve /healthz: the ordering is guaranteed
    # rather than a race between two threads waking. On correct code the check stays asleep until /healthz has
    # answered or the 20 s release timeout passes. The timeout cannot go: in the regression the stub holds the loop,
    # and nothing else can release it.
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()

    def slow_check(token, **_):
        entered.set()
        release.wait(timeout=20)
        returned.set()
        return True, "t-12345678", "svc:console"

    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", slow_check)
    # ONE PORTAL, SHARED, hence the `with`: a `TestClient` used outside a `with` block opens a fresh event loop per
    # call, so two concurrent calls would never share one regardless of whether the route blocks.
    with TestClient(server.create_app(token=FULL), raise_server_exceptions=False) as client:
        worker = threading.Thread(target=lambda: client.post(
            "/v1/anthropic/v1/messages", content=json.dumps(BODY),
            headers={"Authorization": "Bearer a-capability", "content-type": "application/json"}), daemon=True)
        worker.start()
        try:
            assert entered.wait(timeout=10), "the forwarded call never reached the capability check"
            answer = client.get("/healthz")
            healthz_beat_the_check = not returned.is_set()
        finally:
            release.set()
            worker.join(timeout=10)

    assert answer.status_code == 200
    assert healthz_beat_the_check, (
        "/healthz answered only after the hung capability check returned — the event loop was blocked, which means "
        "a blocking step in the forwarder is running on it")
