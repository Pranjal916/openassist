"""A Stop cuts a model call that is waiting on the wire."""

from __future__ import annotations

import socket
import threading
import time

import httpx2
import pytest

from core.clients import hostd as hostd_client
from core.inference import cut as cut_mod
from core.inference import sdk

TRACE = "t-cut-1"


class Silent:
    """hostd as a model that answers nothing: it takes the request and holds the connection, noting when the caller goes."""

    def __init__(self) -> None:
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.taken, self.gone = threading.Event(), threading.Event()
        self.answer = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._hold, args=(conn,), daemon=True).start()

    def _hold(self, conn: socket.socket) -> None:
        conn.settimeout(0.1)
        got = b""
        while b"\r\n\r\n" not in got:
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                self.gone.set()
                return
            got += chunk
        if got.startswith(b"GET ") or self.answer:                          # a listing, or a call this stub was told to answer: an answer, and the connection is done with
            conn.sendall(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\ncontent-type: application/json\r\n\r\n{}")
            return
        self.taken.set()
        while True:
            try:
                if conn.recv(4096) == b"":                                  # the rest of the request is read and dropped: only the caller leaving ends this
                    self.gone.set()
                    return
            except socket.timeout:
                continue
            except OSError:
                self.gone.set()
                return

    def close(self) -> None:
        self.server.close()


@pytest.fixture
def silent(monkeypatch):
    stub = Silent()
    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.HTTPTransport())
    monkeypatch.setattr(hostd_client, "base_url", lambda: f"http://127.0.0.1:{stub.port}")
    monkeypatch.setattr(hostd_client, "_token", lambda: "a-capability")
    yield stub
    stub.close()


def _post(http, bearer, deadline, emit):
    reply = http.post(f"{hostd_client.base_url()}/v1/openai/custom/chat/completions", content=b"{}", timeout=deadline.timeout())
    reply.raise_for_status()
    return {"text": "an answer", "tool_calls": [], "finish_reason": "stop"}


def _call_in_a_thread(**kw) -> tuple[threading.Thread, dict]:
    out: dict = {}

    def go():
        began = time.monotonic()
        try:
            out["answer"] = sdk.call(_post, timeout_s=30, first_token_s=None, on_delta=None, wait_budget_s=0.0, **kw)
        except BaseException as exc:                                        # noqa: BLE001
            out["error"] = exc
        out["took"] = time.monotonic() - began

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread, out


def test_a_cut_ends_the_wait_for_a_model_that_answers_nothing_and_the_call_returns_as_stopped(silent):
    """A Stop wakes the blocked read, returns an empty stopped answer and closes the connection."""
    thread, out = _call_in_a_thread(cuttable=TRACE)
    assert silent.taken.wait(5), "the call never reached the model"
    time.sleep(0.2)
    assert thread.is_alive(), "the call ended before it was cut"
    assert cut_mod.cut(TRACE) == 1
    thread.join(3)
    assert not thread.is_alive() and "error" not in out and out["took"] < 3
    answer = out["answer"]
    assert answer["finish_reason"] == "stopped" and answer["tool_calls"] == [] and answer["text"] == ""
    assert silent.gone.wait(2), "the connection was left open, so the model's work went on"


def test_a_failure_nobody_cut_is_still_a_failure(silent):
    """A dropped connection raises for the chain to act on; it is not read as a stop."""
    def drop(http, bearer, deadline, emit):
        raise httpx2.RemoteProtocolError("Server disconnected without sending a response.")

    with pytest.raises(hostd_client.HostdRefused):
        sdk.call(drop, timeout_s=5, first_token_s=None, on_delta=None, wait_budget_s=0.0, cuttable=TRACE)


def test_only_the_loops_own_answer_has_a_trace_a_stop_may_cut():
    """A labelled call with no stop to ask, such as the critic's, is never cuttable."""
    from core.obs import log as obslog
    from core.security import metered

    assert metered.stoppable_trace() == ""
    with metered.streaming(metered.ANSWER):
        assert metered.stoppable_trace() == ""
    with obslog.bound_trace(TRACE):
        with metered.streaming(metered.ANSWER, stopped=lambda: False):
            assert metered.stoppable_trace() == TRACE
        assert metered.stoppable_trace() == ""


def test_a_call_made_after_the_cut_is_cut_the_moment_it_connects(silent, monkeypatch):
    """The watcher cuts every poll while the stop stands, but a call that connects between two polls must not wait for the next one."""
    with cut_mod.watched(TRACE) as flight:
        flight.cut()
        out: dict = {}

        def go():
            try:
                with httpx2.Client(transport=httpx2.HTTPTransport(), event_hooks={"request": [flight.hook]}) as http:
                    http.post(f"http://127.0.0.1:{silent.port}/x", content=b"{}", timeout=10)
            except httpx2.HTTPError as exc:
                out["error"] = exc

        thread = threading.Thread(target=go, daemon=True)
        thread.start()
        thread.join(3)
    assert not thread.is_alive() and "error" in out, "a call that began after the cut waited for the model"


def test_a_call_that_is_not_the_loops_answer_is_never_cut(silent):
    """The critic's and the summariser's calls carry no trace to cut: a stop must not turn a summary into an empty one."""
    silent.answer = True
    thread, out = _call_in_a_thread()
    thread.join(5)
    assert out["answer"]["text"] == "an answer"
    assert cut_mod.cut(TRACE) == 0


def test_another_runs_call_is_not_cut(silent):
    thread, out = _call_in_a_thread(cuttable="t-someone-else")
    assert silent.taken.wait(5)
    assert cut_mod.cut(TRACE) == 0
    time.sleep(0.2)
    assert thread.is_alive(), "a stop on one run cut another run's call"
    cut_mod.cut("t-someone-else")
    thread.join(3)
    assert out["answer"]["finish_reason"] == "stopped"


# ------------------------------------------------------------------------------------ what is cuttable --

# --------------------------------------------------------------------- the one key the cut reaches a socket by --


def test_a_request_that_names_its_own_trace_keeps_it_and_the_loss_of_the_cut_is_said(caplog):
    """An SDK that sets `trace` itself would leave the connection out of the flight, and a Stop would then wait out the model with nothing said: the hook leaves the SDK's own callback alone and warns."""
    import logging

    def theirs(event, info):
        return None

    request = httpx2.Request("POST", "http://127.0.0.1/x", extensions={"trace": theirs})
    with caplog.at_level(logging.WARNING, logger=cut_mod.__name__):
        cut_mod.Flight().hook(request)
    assert request.extensions["trace"] is theirs
    assert "Stop cannot cut" in caplog.text
