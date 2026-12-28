"""`core.sandbox.runner.protocol.run_shell`: the one place both lanes actually fork a shell."""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

import pytest

from core.sandbox.runner import protocol
from tests import doubles


def test_a_timeout_kills_the_whole_process_group_not_only_the_shell(tmp_path):
    """`subprocess.run(..., timeout=)` kills `sh` alone; a backgrounded grandchild (`sleep 300 &`) survives it, keeps its pid and goes on holding whatever it had open — the one thing a long-lived executor with a `pids_limit` cannot afford across a turn boundary."""
    pid_file = tmp_path / "pid"
    status, exit_code, raw = protocol.run_shell(
        f"sleep 300 & echo $! > {pid_file}; sleep 2",
        cwd=tmp_path, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, timeout_s=1.0)

    assert status == "timeout"
    assert exit_code is None

    pid = int(pid_file.read_text().strip())
    # SIGKILL IS ASYNCHRONOUS: the signal is sent, not waited for, so the pid can answer
    # `kill(pid, 0)` for a few milliseconds after `run_shell` already returned.
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_a_command_that_finishes_in_time_is_unaffected(tmp_path):
    status, exit_code, raw = protocol.run_shell(
        "echo hi", cwd=tmp_path, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        timeout_s=10.0)
    assert status == "ok"
    assert exit_code == 0
    assert raw.strip() == b"hi"


ORPHAN_LIFETIME_S = 12


def _orphan_command(pid_file) -> str:
    """Prints a line, then starts a grandchild that leaves the process group (`setsid`) and keeps stdout/stderr open for a while, while the shell itself sleeps past the timeout."""
    grandchild = (f"import os, time; os.setsid(); open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
                  f"time.sleep({ORPHAN_LIFETIME_S})")
    # `-I -S`: no site import, so the grandchild reaches `setsid()` in milliseconds even on a
    # loaded machine and cannot be taken by the group kill while it is still booting.
    return f"echo before; {sys.executable} -I -S -c \"{grandchild}\" & sleep 60"


@pytest.mark.slow
def test_a_setsid_grandchild_does_not_pin_the_call_past_the_reap_bound(tmp_path, monkeypatch):
    """The group kill misses a grandchild that called `setsid()`, and it still holds the pipes, so an unbounded `communicate()` blocked for its whole remaining life (a pinned runner slot, a caller that never got its reply)."""
    monkeypatch.setenv(protocol.REAP_ENV, "0.5")
    pid_file = tmp_path / "orphan.pid"
    status, exit_code, raw = protocol.run_shell(
        _orphan_command(pid_file), cwd=tmp_path,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, timeout_s=5.0)

    orphan = int(pid_file.read_text().strip())
    os.kill(orphan, 0)  # still alive: the group kill really did miss it
    assert (status, exit_code) == ("timeout", None)
    assert raw.strip() == b"before"


class _FakePipe:
    def __init__(self, closed: list[str], name: str) -> None:
        self._closed, self._name = closed, name
        self.closed = False

    def close(self) -> None:
        self.closed = True
        self._closed.append(self._name)


class _FakePopen:
    """A `Popen` whose pipes are never read (`protocol._drain` is scripted by the test) and whose shell never exits by itself."""

    pid = 4242
    returncode = 0

    def __init__(self, *_args, **_kwargs) -> None:
        self.wait_timeouts: list[float | None] = []
        self.closed: list[str] = []
        self.stdout = _FakePipe(self.closed, "stdout")
        self.stderr = _FakePipe(self.closed, "stderr")

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        return self.returncode


@pytest.fixture
def fake_popen(monkeypatch):
    """Install a `_FakePopen` at `protocol.subprocess.Popen` and make `protocol._drain` answer `script` in turn (each call's answer, and the deadline it was given, recorded in `install.drains`)."""
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(protocol.os, "getpgid", lambda pid: pid + 1)
    monkeypatch.setattr(protocol.os, "killpg", lambda pgid, sig: killed.append((pgid, sig)))
    made: list[_FakePopen] = []
    drains: list[float] = []

    def install(script: list[bool]) -> list[_FakePopen]:
        answers = list(script)

        def drain(proc, pipes, deadline, on_output=None):
            drains.append(deadline - protocol.time.monotonic())
            return answers.pop(0)

        def factory(*args, **kwargs):
            made.append(_FakePopen(*args, **kwargs))
            return made[-1]
        monkeypatch.setattr(protocol.subprocess, "Popen", factory)
        monkeypatch.setattr(protocol, "_drain", drain)
        return made  # filled by the call under test
    install.killed, install.drains = killed, drains
    return install


def test_a_post_kill_timeout_waits_one_reap_bound_closes_the_pipes_and_reaps_once(
        fake_popen, monkeypatch, tmp_path):
    """The orphan case without an orphan: the first read expires, the group is killed, the second (bounded by the reap bound) expires too with what was read so far, and the pipes are dropped and the shell reaped with one bounded `wait`."""
    monkeypatch.setenv(protocol.REAP_ENV, "0.5")
    made = fake_popen([False, False])

    result = protocol.run_shell("ignored", cwd=tmp_path, env={}, timeout_s=5.0)

    (proc,) = made
    assert [round(left) for left in fake_popen.drains] == [5, 0] and 0 < fake_popen.drains[1] <= protocol.reap_wait_s() == 0.5
    assert fake_popen.killed == [(proc.pid + 1, protocol.signal.SIGKILL)]
    assert sorted(proc.closed) == ["stderr", "stdout"], "each pipe closed once, whichever way the call ended"
    assert proc.wait_timeouts == [0.5]
    assert result == ("timeout", None, b"")


def test_a_post_kill_read_that_finishes_in_time_closes_the_pipes_once_and_reaps(
        fake_popen, monkeypatch, tmp_path):
    """The group kill worked: the second read reaches the end of both pipes, so there is no orphan to abandon; the pipes are still closed, which `communicate` did."""
    monkeypatch.setenv(protocol.REAP_ENV, "0.5")
    made = fake_popen([False, True])

    result = protocol.run_shell("ignored", cwd=tmp_path, env={}, timeout_s=5.0)

    (proc,) = made
    assert len(fake_popen.drains) == 2
    assert sorted(proc.closed) == ["stderr", "stdout"]
    assert proc.wait_timeouts == [0.5]
    assert result == ("timeout", None, b"")


def test_the_fast_path_never_kills_and_reaps_the_shell_once(fake_popen, tmp_path):
    """Control: a first read that reaches the end of both pipes, and a shell that has left, is the whole call."""
    made = fake_popen([True])

    result = protocol.run_shell("ignored", cwd=tmp_path, env={}, timeout_s=5.0)

    (proc,) = made
    assert len(proc.wait_timeouts) == 1 and proc.wait_timeouts[0] <= 5.0
    assert sorted(proc.closed) == ["stderr", "stdout"]
    assert fake_popen.killed == []
    assert result == ("ok", 0, b"")


@pytest.mark.parametrize("value", ["0", "-1", "soon", "nan", ""])
def test_an_unusable_reap_bound_refuses_and_names_its_key(monkeypatch, value):
    monkeypatch.setenv(protocol.REAP_ENV, value)
    with pytest.raises(ValueError, match=protocol.REAP_ENV):
        protocol.reap_wait_s()


def test_the_reap_bound_has_a_documented_default(monkeypatch):
    monkeypatch.delenv(protocol.REAP_ENV, raising=False)
    assert protocol.reap_wait_s() == protocol.DEFAULT_REAP_S > 0


REPO = Path(__file__).resolve().parents[2]
ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}


def _run(command: str, tmp_path, env=None) -> tuple[int | None, str]:
    status, exit_code, raw = protocol.run_shell(command, cwd=tmp_path, env=env or ENV, timeout_s=20.0)
    assert status == "ok"
    return exit_code, raw.decode(errors="replace")


@pytest.mark.parametrize("spelling, name", [
    ("PATH=/e probe", "PATH"), ("export PATH=/e", "PATH"), ("PATH=/e; export PATH", "PATH"), ("unset PATH", "PATH"),
    ("read PATH <<EOF\n/e\nEOF", "PATH"), ("readonly PATH=/e", "PATH"), ("LD_PRELOAD=/e.so true", "LD_PRELOAD"),
    ("export PYTHONPATH=/e", "PYTHONPATH"), ("BASH_ENV=/e true", "BASH_ENV"), ("GIT_EXEC_PATH=/e git status", "GIT_EXEC_PATH"),
    ("export PROMPT_COMMAND=true", "PROMPT_COMMAND"), ("export NODE_OPTIONS=--require=/e", "NODE_OPTIONS"),
    ("declare -x PATH=/e", "PATH"), ("printf -v PATH /e", "PATH"), ("f() { local PATH=/e; probe; }; f", "PATH"),
])
def test_a_command_cannot_assign_a_name_that_picks_the_code_a_program_runs(spelling, name, tmp_path):
    """The room's shell is bash (`protocol.SHELL`), and `run_shell` makes every watched name read-only before the command's first word, so a spelling the gateway's reading of the line never named (`gateway/internal/shell/envchange.go`) still cannot set one."""
    (tmp_path / "e").mkdir()
    (tmp_path / "e" / "probe").write_text("#!/bin/sh\necho HIJACKED\n")
    (tmp_path / "e" / "probe").chmod(0o755)
    command = spelling.replace("/e", str(tmp_path / "e")) + f'\necho "[${{{name}-unset}}]"'
    exit_code, out = _run(command, tmp_path)
    assert "HIJACKED" not in out and (f"[{ENV.get(name, 'unset')}]" in out or exit_code != 0), (exit_code, out)
    assert re.search(r"read.?only", out), f"the shell did not say the name is read-only: {out!r}"


def test_the_bash_tool_runs_bash_so_a_brace_names_each_file_as_the_gateway_read_it(tmp_path):
    """The gateway reads a line as bash (`gateway/internal/shell/parse.go`, brace expansion included); the room must run it the same way."""
    assert protocol.SHELL == "/bin/bash"
    assert _run("mkdir d && touch d/{a,b}.md && ls d", tmp_path) == (0, "a.md\nb.md\n")


def test_an_ordinary_assignment_and_a_command_that_only_reads_a_watched_name_are_untouched(tmp_path):
    assert _run('FOO=1 sh -c \'echo "$FOO"\'', tmp_path) == (0, "1\n")
    assert _run('export FOO=2; echo "$FOO"; echo "$PATH" | grep -c .', tmp_path) == (0, "2\n1\n")
    exit_code, out = _run("env | grep -c '^LD_PRELOAD='", tmp_path)
    assert (exit_code, out.strip()) == (1, "0"), "a name made read-only while unset is not handed to a child as empty"


def test_the_lock_is_the_gateways_watched_names_and_the_one_that_turns_its_prefix_family_on():
    go = (REPO / "gateway/internal/shell/envchange.go").read_text(encoding="utf-8")
    table = go[go.index("var dangerousEnvVars"):go.index("dangerousEnvPrefixes")]
    names = set(re.findall(r'^\t"([A-Z0-9_]+)":', table, re.M))
    assert names, "the gateway's table was not found"
    forced = {f"GIT_CONFIG_{part}_{i}" for i in range(len(protocol.GIT_FORCED)) for part in ("KEY", "VALUE")}
    assert set(protocol.WATCHED_ENV) == names | {"GIT_CONFIG_COUNT"} | forced
    assert len(set(protocol.WATCHED_ENV)) == len(protocol.WATCHED_ENV)


def test_an_unlocked_command_may_assign_a_watched_name_and_a_locked_one_may_not(tmp_path):
    """`locked=False` is for a command a human tapped (the signed ticket's `approved` claim, `core/sandbox/runner/server.py`) and for the host lane."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "probe").write_text("#!/bin/sh\necho FROM-THE-VENV\n")
    (tmp_path / "bin" / "probe").chmod(0o755)
    (tmp_path / "activate").write_text(f'PATH="{tmp_path}/bin:$PATH"\nexport PATH\n')
    command = ". ./activate && probe"

    exit_code, out = _run(command, tmp_path)  # locked, as every command is unless told otherwise
    assert exit_code != 0 and "FROM-THE-VENV" not in out and re.search(r"read.?only", out), (exit_code, out)

    status, exit_code, raw = protocol.run_shell(command, cwd=tmp_path, env=ENV, timeout_s=20.0, locked=False)
    assert (status, exit_code, raw.decode().strip()) == ("ok", 0, "FROM-THE-VENV")
    assert _run("./bin/probe", tmp_path) == (0, "FROM-THE-VENV\n"), "the venv's program by path, as the offline notes spell it, runs locked"


# ----------------------------------------------------------- the pipes closing at the deadline, and a read that fails

def test_a_command_whose_pipes_closed_at_the_deadline_is_not_reported_as_a_timeout(fake_popen, monkeypatch, tmp_path):
    """The pipes closed with no time left, so the wait for the shell to be reaped was `wait(timeout=0)`, which raises for a shell that has not been collected yet and read as the command never ending."""
    made = fake_popen([True])

    def reaped_after_a_moment(self, timeout=None):
        self.wait_timeouts.append(timeout)
        if timeout < 0.05:
            raise protocol.subprocess.TimeoutExpired("sh", timeout)
        return 0

    monkeypatch.setattr(_FakePopen, "wait", reaped_after_a_moment)
    status, exit_code, _raw = protocol.run_shell("ignored", cwd=tmp_path, env={}, timeout_s=0.0001)

    (proc,) = made
    assert (status, exit_code) == ("ok", 0)
    assert proc.wait_timeouts and proc.wait_timeouts[0] >= protocol.EXIT_GRACE_S > 0
    assert fake_popen.killed == []


def test_a_shell_that_stays_after_closing_its_pipes_is_still_a_timeout_and_its_group_is_killed(fake_popen, monkeypatch, tmp_path):
    """The grace is for being reaped, not a second deadline: a shell that is still there after it is the command that never ended."""
    made = fake_popen([True, True])
    monkeypatch.setattr(protocol, "EXIT_GRACE_S", 0.01)
    answers = iter([protocol.subprocess.TimeoutExpired("sh", 0.01), 0])

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        answer = next(answers)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(_FakePopen, "wait", wait)

    status, exit_code, _raw = protocol.run_shell("ignored", cwd=tmp_path, env={}, timeout_s=0.0001)

    (proc,) = made
    assert (status, exit_code) == ("timeout", None)
    assert fake_popen.killed == [(proc.pid + 1, protocol.signal.SIGKILL)]


def test_a_read_that_fails_takes_the_process_group_with_it_so_nothing_is_left_running_that_stop_cannot_reach(tmp_path, monkeypatch):
    """An `OSError` out of `os.read` left the shell and everything it forked running, already out of `_LIVE`."""
    made: list = []
    real_popen = protocol.subprocess.Popen
    pid_file = tmp_path / "sleeper.pid"

    def popen(*args, **kwargs):
        made.append(real_popen(*args, **kwargs))
        return made[-1]

    class BrokenRead:
        """`os` as the protocol sees it, with only `read` failing (patching `os.read` itself would break `subprocess`'s own read of its start-up pipe), and not before the command has forked the process the test looks for."""

        def __getattr__(self, name):
            return getattr(os, name)

        @staticmethod
        def read(fd, size):
            for _ in range(200):
                if pid_file.exists() and pid_file.read_text().strip():
                    break
                time.sleep(0.05)
            raise OSError(5, "Input/output error")

    monkeypatch.setattr(protocol.subprocess, "Popen", popen)
    monkeypatch.setattr(protocol, "os", BrokenRead())
    try:
        with pytest.raises(OSError, match="Input/output error"):
            protocol.run_shell(f"echo up; sleep 300 & echo $! > {pid_file}; sleep 300", cwd=tmp_path,
                               env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, timeout_s=30.0)
        (proc,) = made
        assert proc.returncode == -protocol.signal.SIGKILL, "the shell was killed and reaped"
        sleeper = int(pid_file.read_text().strip())
        for _ in range(100):                                # the signal is asynchronous
            try:
                os.kill(sleeper, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        with pytest.raises(ProcessLookupError):
            os.kill(sleeper, 0)
        assert protocol._LIVE == {}, "the run's entry is gone as it was"
    finally:
        for proc in made:
            doubles.kill_group(proc)                        # a no-op once the code under test has killed and reaped it
