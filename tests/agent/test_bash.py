"""`bash`: the gateway decides, the runner (or, in the host lane, this process) runs it in the workspace, capped."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from core.sandbox.runner import client as runner_client

from core.agent import toolbox as tools_mod
from core.agent.specs import TOOL_SPECS
from core.inference.model import ChatResult, ToolCall
from core.sandbox.runner.protocol import SOCKET_ENV, USER_CONFIG
from core.security.gateway_client import Decision
from core.types import Caps, Context, Task
from tests.doubles import fresh_db


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "kept.txt").write_text("x")
    monkeypatch.setenv(tools_mod.WORKSPACE_ENV, str(root))
    return root


@pytest.fixture
def host_lane(monkeypatch):
    """The dev host lane is opt-in: it is named, never inferred from a missing socket."""
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)


def test_output_is_capped_with_a_line_that_says_so(workspace, host_lane):
    said = tools_mod.execute("bash", {"command": f"yes x | head -c {tools_mod.MAX_OUTPUT_BYTES + 40000}"}, conn=None,
                             ns="work", cwd=workspace, wall_s=30.0)
    assert "bytes from the middle are not kept" in said
    assert len(said.encode()) < tools_mod.MAX_OUTPUT_BYTES + 200


def test_the_remaining_wall_clock_is_the_timeout(workspace, host_lane):
    said = tools_mod.execute("bash", {"command": "sleep 5"}, conn=None, ns="work",
                             cwd=workspace, wall_s=1.0)
    assert said.startswith("timed out after 1s"), said


def test_the_host_lane_hands_the_command_the_named_environment_and_nothing_else(
        db_conn, workspace, monkeypatch, host_lane):
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_CELL_TOKEN", "a-real-looking-bearer")
    said = tools_mod.execute("bash", {"command": "env | sort"}, conn=db_conn, ns="work",
                             cwd=workspace, wall_s=30.0, trace_id="trace-xyz")
    lines = said.splitlines()[1:]
    names = {line.split("=", 1)[0] for line in lines if "=" in line}
    # `/bin/sh` sets PWD, OLDPWD, SHLVL and `_` itself from the process it is given —
    # `gateway/internal/childenv`'s own header names the same four — so their presence is
    # not a leak; what matters is nothing ELSE rode along.
    shell_added = {"PWD", "OLDPWD", "SHLVL", "_"}
    assert names - shell_added <= {"PATH", "HOME", "LANG", "TERM", "OPENASSIST_RUN_TRACE", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                                   *USER_CONFIG}, names
    assert "OPENASSIST_HOST_ADAPTER_CELL_TOKEN" not in said, said
    assert "OPENASSIST_RUN_TRACE=trace-xyz" in said, said
    assert "TERM=dumb" in said, said


def test_in_a_container_with_no_socket_bash_answers_runner_unavailable_and_runs_nothing(
        workspace, monkeypatch):
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    marker = workspace / "should-not-exist"
    result = tools_mod.perform(
        "bash", {"command": f"touch {marker}"}, conn=None, ns="work", cwd=workspace,
        wall_s=10.0)
    assert result.reason == "runner_unavailable", result
    assert not marker.exists(), "the command ran despite there being no runner to reach"


def test_a_shell_tickets_cwd_matches_where_the_runner_actually_runs_it(
        db_conn, workspace, tmp_path, monkeypatch):
    import json

    from core.agent import gate as loopgate
    from core.types import Context

    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")  # route _bash through the socket lane
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "boot-1")

    def fake_authorize(*, cwd, **_kwargs):
        return Decision("allow", "allowed", "ok", exec_ticket=json.dumps({"cwd": cwd}))

    seen: dict[str, str] = {}

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        seen["runner_cwd"] = str(cwd)
        seen["ticket_cwd"] = json.loads(ticket)["cwd"]
        return runner_client.RunnerResult(0, "ok", "ok")

    monkeypatch.setattr(runner_client, "run", fake_run)

    class _Call:
        def __init__(self, name, arguments, id="c1"):
            self.name, self.arguments, self.id = name, arguments, id

    # DELIBERATELY NOT WHERE BASH WILL RUN — the loop's own scratch directory, a different
    # path than `_bash_cwd` answers, so the test proves the gate stopped conflating them
    # rather than passing by coincidence.
    loop_workdir = tmp_path / "scratch-not-the-workspace"
    loop_workdir.mkdir()

    decision = loopgate.decide(
        _Call("bash", {"command": "echo hi"}), conn=db_conn,
        task=Task(prompt="x", ns="work"), ctx=Context(trace_id="t-cwd"),
        workdir=loop_workdir, decided={}, done={}, wall_s=30.0, authorize=fake_authorize)
    assert decision.allowed and decision.exec_ticket, decision

    tools_mod.perform(
        "bash", {"command": "echo hi"}, conn=db_conn, ns="work", cwd=loop_workdir,
        trace_id="t-cwd", span_id="c1", ticket=decision.exec_ticket, wall_s=30.0)

    assert seen["runner_cwd"] != str(loop_workdir), (
        "the runner cwd equalled the loop's own scratch directory; this test proves "
        "nothing if the two were never going to differ")
    assert seen["ticket_cwd"] == seen["runner_cwd"], (
        f"the ticket's own cwd claim does not match where the runner actually ran it: {seen}")


def test_a_wrong_boot_refusal_surviving_the_retry_is_reported_once_not_retried_again(
        workspace, monkeypatch):
    from core.agent import bash as bash_mod

    presented = []

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        presented.append(ticket)
        return runner_client.RunnerResult(
            None, "refused: wrong_boot", "refused", reason="wrong_boot")

    monkeypatch.setattr(runner_client, "run", fake_run)
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "")
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    asked = []

    def reauthorize():
        asked.append(1)
        return "still-wrong-ticket"

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=reauthorize)

    assert result.reason == "runner_refused"
    assert "wrong_boot" in result.text, result
    assert presented == ["stale-ticket", "still-wrong-ticket"], presented
    assert asked == [1], "reauthorize was asked more than once for a single retry budget"


def test_a_timed_out_retry_reports_its_own_remaining_budget_not_the_original(
        workspace, monkeypatch):
    from core.agent import bash as bash_mod

    clock = {"now": 100.0}
    monkeypatch.setattr(bash_mod.time, "monotonic", lambda: clock["now"])

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        if ticket == "stale-ticket":
            clock["now"] += 6.0  # the first attempt uses 6 of the 10s budget
            return runner_client.RunnerResult(
                None, "refused: wrong_boot", "refused", reason="wrong_boot")
        return runner_client.RunnerResult(None, "", "timeout")  # the retry times out

    monkeypatch.setattr(runner_client, "run", fake_run)
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "")
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=lambda: "fresh-ticket")

    assert result.reason == "timeout"
    assert result.text.startswith("timed out after 4s"), result


@pytest.mark.slow
@pytest.mark.parametrize("asks_first", [True, False])
def test_a_runs_own_shell_typing_schedule_run_reaches_no_schedule_and_no_database(
        db_conn, tmp_path, workspace, monkeypatch, asks_first, host_lane):
    import json
    import shlex
    import subprocess
    import sys

    from core.sandbox.runner.protocol import named_env

    (tmp_path / "home").mkdir()
    (tmp_path / "memory").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_SCHEDULE_PATH", str(tmp_path / "schedule.json"))
    (tmp_path / "schedule.json").write_text(json.dumps({"jobs": [{
        "name": "asks-first", "task": "curate yesterday", "handler": "curate",
        "every": "day", "at": "03:00", "tz": "UTC", "box": "console", "manual_approve": asks_first}]}))

    # THE COMMAND'S PYTHON MUST NOT COMPILE COLD INSIDE THE WALL. `HOME` is the workspace, so
    # `core/__init__` would put its bytecode cache under it, empty, and every module the CLI
    # imports would be compiled again: seconds on a quiet machine, past `wall_s` on a loaded
    # one. The cache is neither state nor a secret, so it is named for this command alone (the
    # named environment stays as it is), and it is filled first, under no wall, by the same
    # command in the same environment.
    prefix = sys.pycache_prefix
    assert prefix, "core/__init__ names this process's bytecode cache when no operator did"
    # The CLI is the checkout's under test, not whatever this interpreter's install points at. `env` sets
    # it, since the shell holds `PYTHONPATH` read-only (`WATCHED_ENV`).
    checkout = shlex.quote(str(Path(__file__).resolve().parents[2]))
    typed = f"env PYTHONPATH={checkout} {sys.executable} -m core.cli schedule run asks-first"
    subprocess.run(typed, shell=True, cwd=workspace, capture_output=True, timeout=900,
                   env={**named_env("warm-cache"), "PYTHONPYCACHEPREFIX": prefix})

    said = tools_mod.execute(
        "bash", {"command": f"PYTHONPYCACHEPREFIX={shlex.quote(prefix)} {typed}"},
        conn=db_conn, ns="work", cwd=workspace, wall_s=120.0, trace_id="trace-room")

    ran = db_conn.execute("SELECT status FROM job_runs WHERE job = 'asks-first'").fetchall()
    cards = db_conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]
    assert (ran, cards) == ([], 0), (
        f"asks_first={asks_first}: the shell reached the real schedule or the real "
        f"database; bash said {said}")
    assert said.startswith("exit 2") and "no job named" in said, (
        f"asks_first={asks_first}: expected the CLI to find no schedule at all; bash said "
        f"{said}")
    assert not (workspace / ".openassist" / "data" / ".cache" / "pycache").exists(), (
        f"asks_first={asks_first}: the command compiled its modules into its own HOME; bash said {said}")


class _Scripted:
    provider = "ollama-local"

    def __init__(self, *turns):
        self.turns = list(turns)

    def chat(self, messages, **kw):
        return self.turns.pop(0) if self.turns else ChatResult(text="done", model="m",
                                                                provider=self.provider)


def _drive(conn, client):
    from core.agent.turn import AgentLoop

    adapter = AgentLoop(conn, client=client, model="m")

    async def go():
        return [e async for e in adapter.run_task(Task(prompt="x", ns="work"), Context(),
                                                  Caps())]
    return asyncio.run(go())


@pytest.mark.usefixtures("host_lane")
@pytest.mark.parametrize("decision,status", [
    (Decision("need_approval", "irreversible-needs-approval", "rm is irreversible"),
     "needs_approval"),
    (Decision("deny", "tool-denied", "no"), "denied"),
])
def test_a_held_or_denied_command_runs_nothing(tmp_path, workspace, monkeypatch, decision,
                                               status):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp_path / "brains"))
    asked = []

    def gate(**kwargs):
        asked.append((kwargs.get("tool"), (kwargs.get("tool_input") or {}).get("command")))
        return decision

    monkeypatch.setattr("core.agent.turn.authorize", gate)
    conn = fresh_db(tmp_path / "m.db")
    call = ToolCall(id="call_1", name="bash", arguments={"command": "rm -rf " + str(workspace)})
    events = _drive(conn, _Scripted(ChatResult(text="", model="m", provider="ollama-local",
                                               tool_calls=(call,))))
    assert asked == [("bash", f"rm -rf {workspace}")], "the gateway was not asked first"
    assert (workspace / "kept.txt").exists(), "the command ran without a decision"
    assert status in [e.status for e in events if e.kind == "tool_call"], (
        [(e.kind, e.status) for e in events])


# ------------------------------------------------------------
# merged from test_toolspecs.py: The tool-spec catalog as data — shape pins for the file that cannot import anything.
# ------------------------------------------------------------

from pathlib import Path


def test_every_spec_is_well_formed_and_names_are_unique():
    seen = set()
    for spec in TOOL_SPECS:
        fn = spec.get("function") or {}
        name = fn.get("name")
        assert name and isinstance(name, str), spec
        assert name not in seen, f"duplicate tool spec for {name}"
        seen.add(name)
        assert fn.get("description"), f"{name} offers a model no instructions"
        params = fn.get("parameters") or {}
        for required in params.get("required", []):
            assert required in (params.get("properties") or {}), (
                f"{name} requires parameter {required!r} it never defines")


def test_a_command_past_its_budget_fails_as_a_timeout_and_a_nonzero_exit_does_not(workspace, host_lane):
    """A command past its budget is a timeout; a nonzero exit is not."""
    killed = tools_mod.perform("bash", {"command": "sleep 5"}, conn=None, ns="work",
                               cwd=workspace, wall_s=1.0)
    assert killed.reason == "timeout" and killed.text.startswith("timed out after 1s")
    exited = tools_mod.perform("bash", {"command": "exit 3"}, conn=None, ns="work",
                               cwd=workspace, wall_s=30.0)
    assert exited.reason is None and exited.text.startswith("exit 3"), exited


def test_a_passing_twin_proves_only_wrong_boot_ever_asks_for_a_retry(workspace, monkeypatch):
    """Only a wrong_boot refusal asks for a fresh ticket; any other refusal stands."""
    from core.agent import bash as bash_mod

    monkeypatch.setattr(
        runner_client, "run",
        lambda *a, **k: runner_client.RunnerResult(
            None, "refused: replayed", "refused", reason="replayed"))
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    def must_not_be_called():
        raise AssertionError("reauthorize was asked for a refusal that was not wrong_boot")

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="t",
        reauthorize=must_not_be_called)

    assert result.reason == "runner_refused"
    assert "replayed" in result.text, result


def test_a_passing_twin_proves_the_report_is_not_simply_disabled(workspace, monkeypatch):
    """A command the runner ran is reported to the sentinel once."""
    from core.agent import bash as bash_mod

    reported = []
    monkeypatch.setattr(bash_mod.exec_outcome_mod, "report_exec_outcome",
                        lambda **kw: reported.append(kw))
    monkeypatch.setattr(runner_client, "run",
                        lambda *a, **k: runner_client.RunnerResult(0, "ok", "ok", nonce="n1"))
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    result = bash_mod._bash_over_the_socket("echo hi", cwd=workspace, budget=10.0,
                                            trace_id="t1")
    assert result.text.startswith("exit 0")
    assert len(reported) == 1 and reported[0]["status"] == "ok", reported


def test_runner_unavailable_is_not_reported_as_a_refused_exec(workspace, monkeypatch):
    """A runner that cannot be reached is not reported as a runner reply."""
    from core.agent import bash as bash_mod

    monkeypatch.delenv(SOCKET_ENV, raising=False)  # core.sandbox.runner.client.run answers on its own
    reported = []
    monkeypatch.setattr(bash_mod.exec_outcome_mod, "report_exec_outcome",
                        lambda **kw: reported.append(kw))

    result = bash_mod._bash_over_the_socket("echo hi", cwd=workspace, budget=10.0,
                                            trace_id="t1")
    assert result.reason == "runner_unavailable", result
    assert reported == [], f"a socket failure was reported as a runner reply: {reported}"


def test_no_reauthorize_callback_reports_wrong_boot_without_a_second_attempt(
        workspace, monkeypatch):
    """With no reauthorize callback a wrong_boot refusal stands and nothing runs twice."""
    from core.agent import bash as bash_mod

    presented = []

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        presented.append(ticket)
        return runner_client.RunnerResult(
            None, "refused: wrong_boot", "refused", reason="wrong_boot")

    monkeypatch.setattr(runner_client, "run", fake_run)
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "")
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket")

    assert result.reason == "runner_refused"
    assert "wrong_boot" in result.text, result
    assert presented == ["stale-ticket"]


def test_a_wrong_boot_refusal_asks_reauthorize_once_and_retries_with_its_ticket(
        workspace, monkeypatch):
    """A wrong_boot refusal asks reauthorize once and retries on the fresh ticket."""
    from core.agent import bash as bash_mod

    presented = []

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        presented.append(ticket)
        if ticket == "stale-ticket":
            return runner_client.RunnerResult(
                None, "refused: wrong_boot", "refused", reason="wrong_boot")
        return runner_client.RunnerResult(0, "hi", "ok", nonce="n1")

    monkeypatch.setattr(runner_client, "run", fake_run)
    refreshed = []
    monkeypatch.setattr(runner_client, "boot_id",
                        lambda *, refresh=False: refreshed.append(refresh))
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    asked = []

    def reauthorize():
        asked.append(1)
        return "fresh-ticket"

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=reauthorize)

    assert result.text.startswith("exit 0"), result
    assert presented == ["stale-ticket", "fresh-ticket"], presented
    assert asked == [1], "reauthorize was not asked exactly once"
    assert refreshed == [True], "the cached boot id was not refreshed on wrong_boot"


def test_a_reauthorize_with_nothing_to_offer_leaves_the_wrong_boot_refusal_standing(
        workspace, monkeypatch):
    """An empty ticket from reauthorize is never presented; the refusal stands."""
    from core.agent import bash as bash_mod

    presented = []

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        presented.append(ticket)
        return runner_client.RunnerResult(
            None, "refused: wrong_boot", "refused", reason="wrong_boot")

    monkeypatch.setattr(runner_client, "run", fake_run)
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "")
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    asked = []

    def reauthorize():
        asked.append(1)
        return ""

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=reauthorize)

    assert result.reason == "runner_refused"
    assert "wrong_boot" in result.text, result
    assert asked == [1]
    assert presented == ["stale-ticket"], "a ticket reauthorize never produced was presented"


def test_the_retry_budget_comes_from_the_read_taken_after_reauthorize_returns(
        workspace, monkeypatch):
    """The retry gets only the time left after reauthorize returned."""
    from core.agent import bash as bash_mod

    clock = {"now": 100.0}
    monkeypatch.setattr(bash_mod.time, "monotonic", lambda: clock["now"])

    timeouts = []

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        timeouts.append(timeout_s)
        if ticket == "stale-ticket":
            clock["now"] += 4.0  # the first attempt uses 4 of the 10s budget
            return runner_client.RunnerResult(
                None, "refused: wrong_boot", "refused", reason="wrong_boot")
        return runner_client.RunnerResult(0, "hi", "ok", nonce="n1")

    monkeypatch.setattr(runner_client, "run", fake_run)
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "")
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    def reauthorize():
        clock["now"] += 3.0  # of the 6s left at t=4, the round trip itself spends 3
        return "fresh-ticket"

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=reauthorize)

    assert result.text.startswith("exit 0"), result
    assert timeouts == [10.0, 3.0], (
        "the retry's own budget must be the 3s left after reauthorize returned, not the 6s "
        "left right after the wrong_boot refusal")


def test_the_retry_is_skipped_once_its_own_deadline_is_exhausted(workspace, monkeypatch):
    """No retry once the deadline is spent; the boot id is still refreshed."""
    from core.agent import bash as bash_mod

    clock = {"now": 100.0}
    monkeypatch.setattr(bash_mod.time, "monotonic", lambda: clock["now"])

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        clock["now"] += 11.0  # more than the whole 10s budget elapsed getting refused
        return runner_client.RunnerResult(
            None, "refused: wrong_boot", "refused", reason="wrong_boot")

    monkeypatch.setattr(runner_client, "run", fake_run)
    refreshed = []
    monkeypatch.setattr(runner_client, "boot_id",
                        lambda *, refresh=False: refreshed.append(refresh))
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    asked = []

    def reauthorize():
        asked.append(1)
        return "fresh-ticket"

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=reauthorize)

    assert result.reason == "runner_refused"
    assert "wrong_boot" in result.text, result
    assert asked == [], "reauthorize was asked after its own deadline had already passed"
    assert refreshed == [True], (
        "the cached boot id must still be refreshed even when the retry itself is skipped")


def test_the_retry_is_skipped_when_reauthorize_itself_exhausts_the_deadline(
        workspace, monkeypatch):
    """No retry when reauthorize's own round trip used up the deadline."""
    from core.agent import bash as bash_mod

    clock = {"now": 100.0}
    monkeypatch.setattr(bash_mod.time, "monotonic", lambda: clock["now"])

    timeouts = []

    def fake_run(command, *, cwd, timeout_s, trace_id, ticket="", on_output=None):
        timeouts.append(timeout_s)
        clock["now"] += 6.0  # the first attempt itself takes 6 of the 10s budget
        return runner_client.RunnerResult(
            None, "refused: wrong_boot", "refused", reason="wrong_boot")

    monkeypatch.setattr(runner_client, "run", fake_run)
    monkeypatch.setattr(runner_client, "boot_id", lambda *, refresh=False: "")
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")

    def reauthorize():
        clock["now"] += 5.0  # the gateway round trip costs more than the 4s left at t=6
        return "fresh-ticket"

    result = bash_mod._bash_over_the_socket(
        "echo hi", cwd=workspace, budget=10.0, trace_id="t1", ticket="stale-ticket",
        reauthorize=reauthorize)

    assert result.reason == "runner_refused"
    assert "wrong_boot" in result.text, result
    assert timeouts == [10.0], (
        "the retry ran even though reauthorize's own round trip had used up the deadline")
