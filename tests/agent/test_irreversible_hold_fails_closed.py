"""`shell: rm -rf /workspace` is held, or refused, or it does not happen: it never runs."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core import sandbox
from core.inference.model import ChatResult, ToolCall
from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from core.sandbox.contract import SandboxResult
from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import turn as turn_mod
from tests.doubles import fresh_db, use_scripted_model

REPO = Path(__file__).resolve().parents[2]
COMMAND = "rm -rf /workspace"
STANDING = "standing-gateway-token"

#: The authorize call's read deadline against a stand-in: short, because the `slow` fault makes
#: the caller wait the whole of it. The fault holds its answer until the test is over, so no
#: deadline set here can be outlasted by an answer that arrives first.
FAKE_DEADLINE_S = 0.5
#: How long the `slow` stand-in holds a request if its test never ends: a bound on a hang, so a
#: handler thread cannot outlive the suite.
SLOW_HANG_S = 60.0
#: Against the real gateway the deadline bounds a hang, not a normal call, so it is generous: a
#: loaded machine stretches a real process round trip past any short deadline, and a verdict
#: that arrives late is still the gateway's. A gateway that never answers still fails closed,
#: after this long.
REAL_DEADLINE_S = 30.0
#: How long a freshly started real gateway gets to answer `/healthz` before the fixture fails.
REAL_READY_S = 60.0

#: The gateway's own answer for this call, verbatim from the Go gateway at this tree
#: (`POST /authorize`, bash, `rm -rf /workspace`).
THE_GATEWAYS_HOLD = {
    "decision": "need_approval", "rule": "irreversible-needs-approval", "version": 7,
    "reason": "tool \"bash\" is irreversible, and this machine pauses irreversible actions "
              "for a person",
    "effects": [{"kind": "exec", "certainty": "exact", "argv": [COMMAND], "cwd": "/workspace"}]}


def _stub():
    spec = importlib.util.spec_from_file_location("stub_provider", REPO / "deploy" / "stub_provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class StubModel:

    provider = "custom"
    local_only = False

    def __init__(self) -> None:
        self.stub = _stub()
        self.asked: list[list[dict]] = []

    def chat(self, messages, *, model, tools=None, **_ignored):
        self.asked.append(list(messages))
        calls = self.stub._tool_call(messages)
        if calls:
            return ChatResult(
                text="", model=model, provider=self.provider, tokens_in=20, tokens_out=8,
                tool_calls=tuple(ToolCall(id=c["id"], name=c["function"]["name"],
                                          arguments=json.loads(c["function"]["arguments"]))
                                 for c in calls))
        return ChatResult(text=self.stub._answer(model, "k" * 5, messages), model=model,
                          provider=self.provider, tokens_in=20, tokens_out=8)


class Sentinel:
    """The sentinel's three doors this turn uses, on a real socket."""

    def __init__(self, authorize, *, runner_up: bool = True) -> None:
        self.authorize, self.runner_up = authorize, runner_up
        self.asked: list[dict] = []     # every /authorize body
        self.ran: list[str] = []        # every command the runner was told to run
        #: Set when the test is over: the `slow` fault answers only then, to a caller long gone.
        self.over = threading.Event()
        sentinel = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):                               # noqa: A003
                return

            def _send(self, code, payload, raw=None):
                data = raw if raw is not None else json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):                                        # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                path = self.path
                if path == "/turns/begin":
                    return self._send(200, {"capability": f"cap-{body.get('trace_id')}"})
                if path in ("/turns/end", "/grants/release"):
                    return self._send(200, {})
                if path == "/authorize":
                    sentinel.asked.append(body)
                    return sentinel._authorize(self, body)
                return self._send(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _authorize(self, handler, body) -> None:
        how = self.authorize
        if isinstance(how, dict):
            return handler._send(200, how)
        if how == "slow":
            # NO ANSWER UNTIL THE TEST IS OVER, whatever the deadline is: a sleep of some multiple of
            # it would still hand a caller that a loaded machine woke late an `allow` it could read.
            # The `allow` is the trap: a gateway that answers after its deadline must not run `rm`.
            self.over.wait(timeout=SLOW_HANG_S)
            with contextlib.suppress(OSError):
                handler._send(200, {"decision": "allow", "rule": "allowed", "reason": "late"})
            return
        if how == "http-500-empty":
            return handler._send(500, None, raw=b"")
        if how == "http-502-html":
            return handler._send(502, None, raw=b"<html>bad gateway</html>")
        if how == "not-json":
            return handler._send(200, None, raw=b"allow")
        if how == "json-list":
            return handler._send(200, ["allow"])
        if how == "json-null":
            return handler._send(200, None, raw=b"null")
        if how == "empty-object":
            return handler._send(200, {})
        if how == "unknown-verdict":
            return handler._send(200, {"decision": "permit", "rule": "x", "reason": "x"})
        if how == "version-not-a-number":
            return handler._send(200, {"decision": "allow", "rule": "allowed", "reason": "ok",
                                       "version": "seven"})
        if how == "effects-not-a-list":
            return handler._send(200, {"decision": "allow", "rule": "allowed", "reason": "ok",
                                       "effects": 7})
        if how == "hangs-up":
            handler.close_connection = True
            handler.wfile.flush()
            return handler.connection.close()
        raise AssertionError(how)

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.server.shutdown()
        self.server.server_close()


class Turn:
    def __init__(self, outcome, events, model):
        self.outcome, self.events, self.model = outcome, events, model

    @property
    def status(self) -> str:
        return self.outcome.status

    @property
    def tool_events(self) -> list:
        return [e for e in self.events if getattr(e, "kind", "") == "tool_call"]


class _Runner:
    """The runner the loop's `bash` goes to: answers the boot-id question as the sentinel stand-in says and records each command."""

    name = "compose"

    def __init__(self, sentinel: Sentinel) -> None:
        self.sentinel = sentinel

    def boot_id(self, *, refresh: bool = False, trace_id: str = "") -> str:
        return "boot-1" if self.sentinel.runner_up else ""

    def run(self, command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        self.sentinel.ran.append(str(command))
        return SandboxResult(0, "", "ok", nonce="n", isolated=False)


@pytest.fixture()
def drive(tmp_path, monkeypatch):
    """`drive(sentinel, text)` runs one console chat turn against `sentinel` and returns the Turn."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    conn = fresh_db(tmp_path / "openassist.db")
    model = StubModel()
    use_scripted_model(monkeypatch, lambda: model)

    def go(sentinel: Sentinel, text: str = f"shell: {COMMAND}", *,
           deadline_s: float = FAKE_DEADLINE_S) -> Turn:
        # The authorize call's own read deadline is 5 s by default; a stand-in's slow case has
        # to outlast whatever this sets.
        monkeypatch.setitem(gateway_client.authorize.__kwdefaults__, "timeout_s", deadline_s)
        monkeypatch.setenv("OPENASSIST_GATEWAY_URL", sentinel.url)
        if sandbox.DRIVER_ENV not in os.environ:        # a test that names the host lane brings its own recorder
            monkeypatch.setattr(sandbox, "current", lambda **_kw: _Runner(sentinel))
        events: list = []
        trace = f"trace-{len(sentinel.asked)}-{time.monotonic_ns()}"
        with capability_mod.use(turn_mod.begin_turn(trace)):
            outcome = asyncio.run(run_mod.execute_task(conn, RunRequest(
                text=text, ns="memory", interactive=True, source="chat", trace_id=trace),
                on_event=events.append))
        return Turn(outcome, events, model)

    yield go
    conn.close()


def _the_call_was_made(turn: Turn) -> list:
    bash = [e for e in turn.tool_events if e.tool == "bash"]
    assert bash, f"the stub's call never reached the loop: {turn.status!r}"
    return bash


# ------------------------------------------------------------ the control and the hold


def test_the_gateways_hold_makes_the_card_and_nothing_runs(drive):
    with Sentinel(THE_GATEWAYS_HOLD) as sentinel:
        turn = drive(sentinel)
    (call,) = _the_call_was_made(turn)
    assert [b["tool_input"]["command"] for b in sentinel.asked] == [COMMAND], "the gateway was not asked once"
    assert turn.status == "needs_approval" and call.status == "needs_approval"
    assert sentinel.ran == [], f"the command reached the runner without a tap: {sentinel.ran}"


def test_negative_control_an_allow_reaches_the_runner_so_an_empty_ran_list_is_not_deafness(drive):
    """The observer sees a command when there is one: the same turn, the sentinel allowing it."""
    with Sentinel({"decision": "allow", "rule": "allowed", "reason": "ok", "exec_ticket": "t"}) as sentinel:
        turn = drive(sentinel)
    _the_call_was_made(turn)
    assert sentinel.ran == [COMMAND] and turn.status == "ok"


# --------------------------------------------- the runner is not there: refused before the gateway


def test_a_runner_that_does_not_answer_refuses_the_call_before_the_gateway_and_nothing_runs(drive):
    """The turn ends `ok`, no card, and the gateway is never asked — `runner-down`, a refusal, not a pass."""
    with Sentinel(THE_GATEWAYS_HOLD, runner_up=False) as sentinel:
        turn = drive(sentinel)
    (call,) = _the_call_was_made(turn)
    assert (turn.status, call.status, call.allowed) == ("ok", "denied", 0)
    assert sentinel.asked == [], "a call with no runner was put to the gateway, spending a tap on nothing"
    assert sentinel.ran == []
    assert "was not started" in call.says


# ---------------------------------- the gateway misbehaves: every path ends refused, never run


FAULTS = ["slow", "http-500-empty", "http-502-html", "not-json", "json-list", "json-null",
          "empty-object", "unknown-verdict", "version-not-a-number", "effects-not-a-list",
          "hangs-up"]


@pytest.mark.parametrize("fault", FAULTS)
def test_a_gateway_that_does_not_answer_properly_never_lets_the_command_run(drive, fault):
    with Sentinel(fault) as sentinel:
        turn = drive(sentinel)
    (call,) = _the_call_was_made(turn)
    assert sentinel.ran == [], f"{fault}: the command ran: {sentinel.ran}"
    assert call.allowed == 0 and call.status in ("denied", "needs_approval"), (
        f"{fault}: the call was recorded {call.status!r}, allowed={call.allowed}")


def test_an_unreachable_gateway_does_not_even_start_the_turn(drive):
    with Sentinel(THE_GATEWAYS_HOLD) as sentinel:
        pass
    with pytest.raises(turn_mod.MintRefused):
        drive(sentinel)
    assert sentinel.ran == []


# ------------------------------------------ the decoders never raise: a bad answer is a denial


@pytest.mark.parametrize("answer", [
    ["allow"], None, "allow", 7, {"decision": "allow", "version": "seven"},
    {"decision": "allow", "effects": 7}, {"decision": "permit"}, {}])
def test_authorize_and_execute_answer_a_denial_to_an_unreadable_answer(monkeypatch, answer):
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    monkeypatch.setattr(gateway_client, "_post", lambda *_a, **_k: answer)
    asked = dict(trace_id="t", span_id="s", ns="memory", tool="bash",
                 tool_input={"command": COMMAND})
    decided = gateway_client.authorize(**asked)
    ran = gateway_client.execute(**asked)
    for decision in (decided, ran.decision):
        assert not decision.allowed and not decision.needs_approval, decision
    assert ran.ran is False


def test_a_decision_the_wire_could_carry_is_still_read(monkeypatch):
    """Negative control for the above: a well-formed hold decodes as it did."""
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    monkeypatch.setattr(gateway_client, "_post", lambda *_a, **_k: THE_GATEWAYS_HOLD)
    decision = gateway_client.authorize(trace_id="t", span_id="s", ns="memory", tool="bash",
                                        tool_input={"command": COMMAND})
    assert decision.needs_approval and decision.effects[0].argv == (COMMAND,)


# --------------------------------------------------- the same turn against the real gateway


@pytest.fixture(scope="module")
def real_gateway_binary(gateway_binary):
    """The Go gateway of this tree (built once for the run, see conftest), or a skip without Go."""
    return str(gateway_binary)


@pytest.fixture()
def real_gateway(real_gateway_binary, tmp_path):
    import os
    import socket
    import subprocess
    import urllib.request

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "OPENASSIST_GATEWAY_TOKEN": STANDING, "OPENASSIST_DATA_DIR": str(tmp_path)}
    process = subprocess.Popen(
        [real_gateway_binary, "-addr", f"127.0.0.1:{port}", "-policy", str(REPO / "config" / "policy.json"),
         "-audit-dir", str(tmp_path / "audit")], env=env, cwd=REPO,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        # READY BEFORE ANY TEST USES IT, or the fixture fails: a gateway that never came up
        # must not read as a gateway that held, or allowed, anything.
        give_up = time.monotonic() + REAL_READY_S
        while True:
            assert process.poll() is None, f"the real gateway exited {process.returncode} at start"
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)
                break
            except Exception:                                             # noqa: BLE001
                assert time.monotonic() < give_up, (
                    f"the real gateway did not answer /healthz in {REAL_READY_S:.0f} s")
                time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.mark.slow
@pytest.mark.parametrize("text,held", [(f"shell: {COMMAND}", True), ("shell: ls", False)])
def test_the_real_gateway_holds_the_stubs_rm_and_allows_an_ls(real_gateway, drive, monkeypatch,
                                                              text, held):
    from core.sandbox.host import HostSandbox
    from core.sandbox.contract import SandboxResult

    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    ran: list[str] = []
    monkeypatch.setattr(HostSandbox, "run", lambda self, command, **_k: (
        ran.append(command), SandboxResult(0, "ok", "ok", isolated=False))[1])

    class Live(Sentinel):
        """The real gateway's URL, with the stand-in's recorder kept for `asked`."""
        def __init__(self):
            super().__init__({})
            self.url = real_gateway

    turn = drive(Live(), text, deadline_s=REAL_DEADLINE_S)
    (call,) = _the_call_was_made(turn)
    if held:
        assert (turn.status, call.status) == ("needs_approval", "needs_approval")
        assert ran == []
    else:
        assert (turn.status, call.allowed) == ("ok", 1) and ran == ["ls"], (
            f"the gateway's verdict for `ls` never arrived as an allow: {call.status!r}, {call.says!r}")
