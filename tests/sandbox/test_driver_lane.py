"""The driver setting picks the lane `bash` runs in, and every process that runs the loop checks it at start."""

from __future__ import annotations

import pytest

from core import sandbox
from core.agent import bash as bash_mod
from core.sandbox.runner.protocol import SOCKET_ENV
from tests.sandbox.fake import FakeSandbox


@pytest.fixture(autouse=True)
def _no_socket_no_container(monkeypatch):
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    monkeypatch.delenv(sandbox.DRIVER_ENV, raising=False)
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    monkeypatch.setattr(bash_mod.exec_outcome_mod, "report_exec_outcome", lambda **k: None)


def _host_must_not_run(monkeypatch):
    ran = []
    monkeypatch.setattr("core.sandbox.host.run_shell",
                        lambda *a, **k: ran.append(a) or ("ok", 0, b"HOST RAN"))
    return ran


def test_the_named_host_driver_runs_on_the_host(monkeypatch, tmp_path):
    """The control for every wall below: only the explicit name reaches the host."""
    monkeypatch.setenv(sandbox.DRIVER_ENV, "host")
    monkeypatch.setenv(sandbox.WORKSPACE_ENV, str(tmp_path))   # the run's own home is made under it
    res = bash_mod._bash({"command": "echo from-the-host"}, wall_s=5.0, where=tmp_path,
                         trace_id="t1")
    assert res.text.startswith("exit 0") and "from-the-host" in res.text
    assert res.isolated is False
    assert sandbox.current().name == "host"


@pytest.mark.parametrize("value", [None, "compose"])
def test_an_unset_or_compose_driver_with_no_socket_never_reaches_the_host(
        monkeypatch, tmp_path, value):
    ran = _host_must_not_run(monkeypatch)
    if value is not None:
        monkeypatch.setenv(sandbox.DRIVER_ENV, value)
    res = bash_mod._bash({"command": "echo hi"}, wall_s=5.0, where=tmp_path, trace_id="t1")
    assert res.reason == "runner_unavailable" and ran == []
    assert sandbox.current().name == "compose"


@pytest.mark.parametrize("value", ["", "Host", "host ", "hosts", "local"])
def test_an_empty_or_unknown_driver_refuses_and_never_reaches_the_host(monkeypatch, value):
    ran = _host_must_not_run(monkeypatch)
    monkeypatch.setenv(sandbox.DRIVER_ENV, value)
    with pytest.raises(sandbox.SandboxConfigError) as err:
        sandbox.current()
    assert sandbox.DRIVER_ENV in str(err.value) and ran == []


def test_the_host_driver_inside_a_container_refuses_naming_the_key(monkeypatch, tmp_path):
    ran = _host_must_not_run(monkeypatch)
    monkeypatch.setenv(sandbox.DRIVER_ENV, "host")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: True)
    with pytest.raises(sandbox.SandboxConfigError) as err:
        sandbox.validate()
    assert sandbox.DRIVER_ENV in str(err.value) and "container" in str(err.value)
    with pytest.raises(sandbox.SandboxConfigError):
        sandbox.current()
    assert ran == []


def test_compose_with_no_socket_in_a_container_refuses(monkeypatch, tmp_path):
    ran = _host_must_not_run(monkeypatch)
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: True)
    res = bash_mod._bash({"command": "echo hi"}, wall_s=5.0, where=tmp_path, trace_id="t1")
    assert res.reason == "runner_unavailable" and ran == []


def test_the_default_driver_with_a_socket_is_the_runner_lane(monkeypatch):
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")
    assert sandbox.current().name == "compose"


@pytest.mark.parametrize("command", ["run", "resume", "serve", "cell"])
def test_every_command_that_runs_the_loop_refuses_a_bad_driver_at_start(monkeypatch, capsys, command):
    from core.cli import entry

    monkeypatch.setenv(sandbox.DRIVER_ENV, "nonsense")
    argv = {"run": ["run", "task"], "resume": ["resume", "t1"]}.get(command, [command])
    assert entry.main(argv) == 2
    assert sandbox.DRIVER_ENV in capsys.readouterr().err


def test_a_command_that_does_not_run_the_loop_is_not_held_to_the_driver(monkeypatch, capsys):
    """The control: the check belongs to the loop's processes, not every command."""
    from core.cli import entry

    monkeypatch.setenv(sandbox.DRIVER_ENV, "nonsense")
    entry.main(["env"])
    assert sandbox.DRIVER_ENV not in capsys.readouterr().err


@pytest.mark.parametrize("action", ["run", "daemon"])
def test_schedule_run_and_daemon_refuse_a_bad_driver_at_start(monkeypatch, capsys, action):
    from core.cli import entry

    monkeypatch.setenv(sandbox.DRIVER_ENV, "nonsense")
    argv = ["schedule", action] + (["somejob"] if action == "run" else [])
    assert entry.main(argv) == 2
    assert sandbox.DRIVER_ENV in capsys.readouterr().err


def test_schedule_status_is_not_held_to_the_driver(monkeypatch, capsys):
    from core.cli import entry

    monkeypatch.setenv(sandbox.DRIVER_ENV, "nonsense")
    entry.main(["schedule", "status"])
    assert sandbox.DRIVER_ENV not in capsys.readouterr().err


@pytest.mark.parametrize("isolated", [True, False])
def test_the_drivers_isolated_value_passes_through_to_the_tool_result(monkeypatch, tmp_path, isolated):
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")
    fake = FakeSandbox(sandbox.SandboxResult(0, "hi", "ok", nonce="n", isolated=isolated,
                                             box="0123456789abcdef" if isolated else None))
    monkeypatch.setattr(sandbox, "current", lambda **kw: fake)
    res = bash_mod._bash({"command": "echo hi"}, wall_s=5.0, where=tmp_path, trace_id="t1")
    assert res.text.startswith("exit 0")
    assert res.isolated is isolated
    assert len(fake.calls) == 1
