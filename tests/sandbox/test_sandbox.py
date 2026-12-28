"""The `Sandbox` seam: where `bash` runs is one declaration with drivers behind it."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.sandbox.runner import client as runner_client
from tests.doubles import fresh_db

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = "core.sandbox.runner.client"


@pytest.fixture(autouse=True)
def _forget_policy_cache():
    from core.security import rails

    yield
    rails.forget()


def _imports_runner_client(source: str) -> bool:
    """True if this source imports the runner's client module by any spelling."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            if any(a.name == FORBIDDEN for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module == FORBIDDEN:
                return True
            if node.module == "core.sandbox.runner" and any(a.name == "client" for a in node.names):
                return True
    return False


def test_the_agent_package_never_imports_the_runner_client():
    offenders = [str(p.relative_to(ROOT)) for p in sorted((ROOT / "core" / "agent").rglob("*.py"))
                 if _imports_runner_client(p.read_text(encoding="utf-8"))]
    assert not offenders, f"core.agent reaches the runner's client directly: {offenders}"


@pytest.mark.parametrize("source", [
    "from core.sandbox.runner import client as runner_client\n",
    "from core.sandbox.runner.client import run\n",
    "import core.sandbox.runner.client\n",
])
def test_the_import_scan_catches_a_direct_import(source):
    assert _imports_runner_client(source)


def test_the_import_scan_passes_the_seam_import():
    assert not _imports_runner_client("from core.sandbox import current\n")


def test_unset_driver_is_compose(monkeypatch):
    from core import sandbox

    monkeypatch.delenv(sandbox.DRIVER_ENV, raising=False)
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/fake/socket")
    assert sandbox.driver_name() == "compose"
    assert sandbox.current().name == "compose"


def test_compose_named_outright_starts(monkeypatch):
    from core import sandbox

    monkeypatch.setenv(sandbox.DRIVER_ENV, "compose")
    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/fake/socket")
    assert sandbox.current().name == "compose"


@pytest.mark.parametrize("value", ["docker", "Compose ", "", "kata", "box"])
def test_an_unknown_driver_refuses_naming_the_key(monkeypatch, value):
    from core import sandbox

    monkeypatch.setenv(sandbox.DRIVER_ENV, value)
    with pytest.raises(sandbox.SandboxConfigError) as err:
        sandbox.validate()
    assert "OPENASSIST_SANDBOX_DRIVER" in str(err.value)


def test_the_cell_refuses_to_start_on_a_bad_driver(monkeypatch):
    from core import sandbox
    from core.cell import app as cell_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv(sandbox.DRIVER_ENV, "kata")
    with pytest.raises(sandbox.SandboxConfigError):
        with TestClient(cell_app.create_app()):
            pass


@pytest.mark.parametrize("reply", [
    runner_client.RunnerResult(0, "hi", "ok", nonce="n"),
    runner_client.RunnerResult(None, "gone", "runner_unavailable"),
    runner_client.RunnerResult(None, "no", "refused", reason="expired"),
    runner_client.RunnerResult(None, "slow", "timeout"),
    runner_client.RunnerResult(None, "boom", "exception", reason="boom"),
])
def test_every_compose_result_says_isolated_false(monkeypatch, reply):
    from core import sandbox

    monkeypatch.setenv("OPENASSIST_RUNNER_SOCKET", "/fake/socket")
    monkeypatch.setattr(runner_client, "run", lambda *a, **k: reply)
    result = sandbox.current().run("echo hi", cwd="/workspace", timeout_s=5.0,
                                   trace_id="t", ticket="x")
    assert result.isolated is False
    assert (result.status, result.exit, result.output, result.reason) == (
        reply.status, reply.exit, reply.output, reply.reason)


def test_a_result_that_claims_isolation_is_refused_by_the_compose_driver():
    """Negative control for the wall above: the type can say True."""
    from core.sandbox import SandboxResult
    from core.sandbox.compose import ComposeSandbox

    assert SandboxResult(0, "", "ok", isolated=True).isolated is True
    with pytest.raises(RuntimeError):
        ComposeSandbox()._stamp(SandboxResult(0, "", "ok", isolated=True))


def test_the_fake_driver_answers_the_same_contract():
    from core.sandbox import Sandbox
    from tests.sandbox.fake import FakeSandbox

    fake = FakeSandbox()
    assert isinstance(fake, Sandbox)
    out = fake.run("echo hi", cwd="/w", timeout_s=1.0, trace_id="t", ticket="")
    assert out.status == "ok" and out.isolated is False
    assert fake.boot_id() == "fake-boot"


def test_bash_over_compose_marks_the_tool_result_not_isolated(monkeypatch, tmp_path):
    from core.agent import bash as bash_mod
    from core.sandbox.runner.protocol import SOCKET_ENV

    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")
    monkeypatch.setattr(runner_client, "run",
                        lambda *a, **k: runner_client.RunnerResult(0, "ok", "ok", nonce="n"))
    monkeypatch.setattr(bash_mod.exec_outcome_mod, "report_exec_outcome", lambda **k: None)
    res = bash_mod._bash({"command": "echo hi"}, wall_s=5.0, where=tmp_path, ticket="t")
    assert res.isolated is False


def _through_the_sink(tmp_path, monkeypatch, tool: str):
    """One tool call, end to end: the real `_bash` over a faked runner reply (or a plain non-bash result)."""
    from types import SimpleNamespace

    from core.agent import bash as bash_mod
    from core.db.events import SqliteEventSink
    from core.agent.loop.frames import span_frame
    from core.views.reads.trace import steps_of
    from core.sandbox.runner.protocol import SOCKET_ENV
    from core.runs import record as looprecord
    from core.runs.record import ToolResult
    from core.types import Caps

    if tool == "bash":
        monkeypatch.setenv(SOCKET_ENV, "/fake/socket")
        monkeypatch.setattr(runner_client, "run",
                            lambda *a, **k: runner_client.RunnerResult(0, "ok", "ok", nonce="n"))
        monkeypatch.setattr(bash_mod.exec_outcome_mod, "report_exec_outcome", lambda **k: None)
        result = bash_mod._bash({"command": "echo hi"}, wall_s=5.0, where=tmp_path, ticket="t")
    else:
        result = ToolResult("found it")
    conn = fresh_db(tmp_path / "t.db")
    sink = SqliteEventSink(conn)
    sink.start_run("tr1", "p", "work", "cheap", "provider:custom", Caps(), 1000,
                   raw_prompt="p", model="m", source="chat")
    call = SimpleNamespace(id="c1", name=tool, arguments={"command": "echo hi"})
    event = looprecord.tool_event(
        call, SimpleNamespace(ns="work"), SimpleNamespace(trace_id="tr1"), "parent",
        __import__("time").monotonic(), allowed=1, provider="custom", model="m",
        tier="cheap", **looprecord.recorded(result))
    sink.emit(event)
    stored = conn.execute("SELECT isolated FROM tool_outputs WHERE trace_id='tr1'").fetchone()[0]
    step = next(s for s in steps_of(conn, "tr1")["steps"] if s["kind"] == "tool_call")
    conn.close()
    return stored, step, span_frame(event)


def test_a_compose_bash_call_stores_reads_and_streams_isolated_false(tmp_path, monkeypatch):
    stored, step, frame = _through_the_sink(tmp_path, monkeypatch, "bash")
    assert stored == 0
    assert step["isolated"] is False
    assert frame["isolated"] is False


def test_a_tool_that_makes_no_claim_stores_null_and_omits_the_key(tmp_path, monkeypatch):
    stored, step, frame = _through_the_sink(tmp_path, monkeypatch, "memory_search")
    assert stored is None
    assert "isolated" not in step
    assert "isolated" not in frame


def _policy(tmp_path, monkeypatch, **overrides):
    import json

    base = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
    body = {**base, **overrides}
    for key in [k for k, v in overrides.items() if v is ...]:
        del body[key]
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(body))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    from core.security import rails

    rails.forget()


def test_the_bash_ceiling_defaults_to_600_and_the_setting_applies(monkeypatch):
    from core.agent import bash as bash_mod

    monkeypatch.delenv(bash_mod.BASH_SECONDS_ENV, raising=False)
    assert bash_mod.ceiling_s() == 600.0
    monkeypatch.setenv(bash_mod.BASH_SECONDS_ENV, "90")
    assert bash_mod.ceiling_s() == 90.0
    monkeypatch.setenv(bash_mod.BASH_SECONDS_ENV, "1")   # control for the 0.5 refusal
    assert bash_mod.ceiling_s() == 1.0


def test_the_setting_is_clamped_to_the_policy_bound(tmp_path, monkeypatch):
    from core.agent import bash as bash_mod

    _policy(tmp_path, monkeypatch, max_bash_seconds=120)
    monkeypatch.setenv(bash_mod.BASH_SECONDS_ENV, "5000")
    assert bash_mod.ceiling_s() == 120.0
    monkeypatch.delenv(bash_mod.BASH_SECONDS_ENV)
    assert bash_mod.ceiling_s() == 120.0   # the default is clamped too


@pytest.mark.parametrize("bad", ["abc", "0", "0.5", "1.5", "-3", "nan", "inf", ""])
def test_an_invalid_setting_refuses_naming_its_key(monkeypatch, bad):
    from core.agent import bash as bash_mod

    monkeypatch.setenv(bash_mod.BASH_SECONDS_ENV, bad)
    with pytest.raises(bash_mod.BashConfigError, match="OPENASSIST_BASH_SECONDS"):
        bash_mod.validate()


@pytest.mark.parametrize("bad", [..., 0, -1, 1.5, "60", True, None])
def test_a_missing_or_invalid_policy_bound_refuses_naming_its_key(tmp_path, monkeypatch, bad):
    from core.agent import bash as bash_mod

    _policy(tmp_path, monkeypatch, max_bash_seconds=bad)
    monkeypatch.delenv(bash_mod.BASH_SECONDS_ENV, raising=False)
    with pytest.raises(bash_mod.BashConfigError, match="max_bash_seconds"):
        bash_mod.validate()


def test_the_shipped_policy_starts(monkeypatch):
    from core.agent import bash as bash_mod

    monkeypatch.delenv(bash_mod.BASH_SECONDS_ENV, raising=False)
    bash_mod.validate()


def test_the_cell_refuses_to_start_on_a_bad_bash_setting(monkeypatch):
    from core.agent import bash as bash_mod
    from core.cell import app as cell_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv(bash_mod.BASH_SECONDS_ENV, "abc")
    with pytest.raises(bash_mod.BashConfigError):
        with TestClient(cell_app.create_app()):
            pass
