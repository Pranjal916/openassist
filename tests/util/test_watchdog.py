"""A service watches its own health and exits when it stays unhealthy, so `restart: unless-stopped` brings it back."""

from __future__ import annotations

import http.server
import os
import signal
import threading

import pytest

from core import runtime
from core.util import watchdog
from core.util.watchdog import FAILURES, Watchdog


class Calls:
    def __init__(self) -> None:
        self.codes: list[int] = []
        self.said: list[str] = []

    def dog(self, check) -> Watchdog:
        return Watchdog("svc", check, exit=self.codes.append, say=self.said.append)


def answers(*results):
    """A check that does what each of `results` says in turn (an exception is raised, False and None are returned) and then stays on the last."""
    seen = iter(results)
    last = [None]

    def check():
        last[0] = next(seen, last[0])
        if isinstance(last[0], Exception):
            raise last[0]
        return last[0]

    return check


def test_three_failures_in_a_row_exit_non_zero_once_the_third_is_seen():
    calls = Calls()
    dog = calls.dog(answers(False))
    dog.step()
    dog.step()
    assert calls.codes == [] and not dog.tripped
    dog.step()
    assert len(calls.codes) == 1 and calls.codes[0] != 0 and dog.tripped
    assert FAILURES == 3


def test_two_failures_and_then_a_success_do_not_exit_and_the_count_starts_again():
    calls = Calls()
    dog = calls.dog(answers(False, False, None, False, False, None))
    for _ in range(6):
        dog.step()
    assert calls.codes == [] and not dog.tripped


def test_a_check_that_raises_is_a_failure_and_a_check_that_returns_nothing_is_a_pass():
    calls = Calls()
    dog = calls.dog(answers(OSError("refused"), TimeoutError("slow"), ValueError("not json")))
    for _ in range(3):
        dog.step()
    assert len(calls.codes) == 1
    assert any("OSError" in line and "refused" in line for line in calls.said)
    passing = Calls().dog(answers(None))
    for _ in range(5):
        passing.step()
    assert not passing.tripped


def test_each_failure_and_the_exit_are_said_in_words():
    calls = Calls()
    dog = calls.dog(answers(False))
    for _ in range(3):
        dog.step()
    assert [("1 of 3" in line, "2 of 3" in line, "3 of 3" in line) for line in calls.said[:3]] == [(True, False, False), (False, True, False), (False, False, True)]
    assert "shutting down" in calls.said[-1] and "svc" in calls.said[-1]


def test_a_long_message_from_a_failing_check_is_cut():
    calls = Calls()
    calls.dog(answers(RuntimeError("x" * 5000))).step()
    assert len(calls.said[0]) < 400


def test_the_default_exit_asks_for_a_normal_shutdown_first_and_exits_hard_only_if_it_is_still_alive():
    killed, hard = [], threading.Event()
    watchdog.terminate(70, kill=lambda pid, sig: killed.append((pid, sig)), hard_exit=lambda code: (killed.append(code), hard.set()), grace_s=0.05)
    assert killed == [(os.getpid(), signal.SIGTERM)], "SIGTERM goes first, and the hard exit has not come yet"
    assert hard.wait(5) and killed[-1] == 70, "a process that did not end on the signal is exited with the code"


def test_the_hard_exits_timer_is_a_daemon_so_a_clean_shutdown_is_not_held_up_by_it(monkeypatch):
    timers = []
    real = threading.Timer
    monkeypatch.setattr(watchdog.threading, "Timer", lambda *a, **k: timers.append(real(*a, **k)) or timers[-1])
    watchdog.terminate(70, kill=lambda pid, sig: None, hard_exit=lambda code: None, grace_s=60)
    assert timers[0].daemon
    timers[0].cancel()


@pytest.fixture
def listener():
    """A server on a loopback port that answers the status the test sets, or hangs when it is `None`."""
    state = {"status": 200}
    hang = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if state["status"] is None:
                hang.wait(5)
                return
            self.send_response(state["status"])
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], state
    hang.set()
    server.shutdown()
    server.server_close()


def test_the_http_probe_passes_on_a_200_and_fails_on_anything_else_or_no_answer(listener, monkeypatch):
    port, state = listener
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")                  # a proxy variable is not read: the probe asks the socket itself
    check = watchdog.http_ok("127.0.0.1", port, "/healthz", timeout=0.5)
    check()
    state["status"] = 503
    with pytest.raises(RuntimeError, match="503"):
        check()
    state["status"] = None
    with pytest.raises(OSError):
        check()
    with pytest.raises(OSError):
        watchdog.http_ok("127.0.0.1", 1, "/healthz", timeout=0.5)()


def test_a_wildcard_bind_is_probed_on_loopback_and_a_named_one_on_itself():
    assert watchdog.probe_host("0.0.0.0") == "127.0.0.1" and watchdog.probe_host("::") == "127.0.0.1"
    assert watchdog.probe_host("127.0.0.1") == "127.0.0.1" and watchdog.probe_host("172.20.0.5") == "172.20.0.5"


@pytest.fixture
def a_service_container(monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setenv(runtime.ROLE_ENV, "vault")


def test_the_loop_checks_after_the_grace_and_stops_once_it_has_exited(a_service_container):
    calls = Calls()
    done = threading.Event()
    thread = watchdog.start("svc", answers(False), every_s=0.001, grace_s=0, exit=lambda code: (calls.codes.append(code), done.set()), say=calls.said.append)
    assert thread is not None and done.wait(5)
    thread.join(5)
    assert not thread.is_alive() and len(calls.codes) == 1


def test_a_healthy_service_is_checked_again_and_again_and_never_exits(a_service_container):
    checked = threading.Semaphore(0)
    calls = Calls()

    def healthy():
        checked.release()

    thread = watchdog.start("svc", healthy, every_s=0.001, grace_s=0, exit=calls.codes.append, say=calls.said.append)
    assert thread is not None and all(checked.acquire(timeout=5) for _ in range(10))
    assert calls.codes == [] and thread.daemon


def test_outside_a_service_container_there_is_no_restart_policy_behind_an_exit_so_nothing_starts(monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    monkeypatch.setenv(runtime.ROLE_ENV, "vault")
    assert watchdog.start("svc", answers(False), every_s=0.001, grace_s=0) is None
    monkeypatch.setattr(runtime, "in_container", lambda: True)          # a container that is no service's, a test run in one
    monkeypatch.delenv(runtime.ROLE_ENV)
    assert watchdog.start("svc", answers(False), every_s=0.001, grace_s=0) is None
