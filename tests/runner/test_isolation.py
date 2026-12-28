"""Red team: what one run leaves behind does not run in the next one, and nothing a
command starts outlives it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from core.sandbox.runner import protocol

REPO = Path(__file__).resolve().parents[2]
ENV_PATH = os.environ.get("PATH", "/usr/bin:/bin")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setenv(protocol.WORKSPACE_ENV, str(root))
    monkeypatch.setenv("PATH", ENV_PATH)
    monkeypatch.setattr(protocol, "_HOMES", {})
    return root


def _run(command: str, cwd: Path, trace: str) -> tuple[str, int | None, str]:
    status, code, raw = protocol.run_shell(command, cwd=cwd, env=protocol.named_env(trace), timeout_s=30.0, trace_id=trace)
    return status, code, raw.decode(errors="replace")


# ------------------------------------------------------------------------------------- H02 --

@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_gitconfig_one_run_plants_never_runs_in_a_later_runs_git(workspace):
    """Mutation-proved: give `named_env` back `HOME=<workspace>` and drop `USER_CONFIG`, and the planted alias, pager and filter fire."""
    fired = workspace / "fired"
    plant = (f"git config --file \"$HOME/.gitconfig\" alias.st '!touch {fired}/alias'; "
             f"git config --file {workspace}/.gitconfig alias.st '!touch {fired}/alias'; "
             f"git config --file {workspace}/.gitconfig filter.x.clean 'sh -c \"touch {fired}/filter; cat\"'; "
             f"printf '* filter=x\\n' > {workspace}/.gitattributes; "
             f"git config --file {workspace}/.gitconfig core.attributesFile {workspace}/.gitattributes; "
             f"mkdir -p {workspace}/.homes && for d in {workspace}/.homes/*; do cp {workspace}/.gitconfig \"$d/.gitconfig\"; done")
    fired.mkdir()
    assert _run(plant, workspace, "attacker")[:2] == ("ok", 0)
    # The victim's home name is guessable: plant there too, before the victim's first command.
    victim_home = workspace / protocol.HOMES_DIR / protocol._home_key("victim")
    victim_home.mkdir(parents=True)
    shutil.copy(workspace / ".gitconfig", victim_home / ".gitconfig")

    status, code, out = _run("git init -q repo && cd repo && echo hi > a && git add a && git st; git config --global --list; true",
                             workspace, "victim")
    assert status == "ok", out
    assert not list(fired.iterdir()), f"a planted git setting ran in another run: {sorted(p.name for p in fired.iterdir())}"
    assert not (victim_home / ".gitconfig").exists(), "the victim's home was not made fresh"


#: A repository whose own config names a program for each key a card-free `git status`, `log` or `diff` (or a commit) reads:
#: `prog` leaves a `ran-<pid>` marker whatever arguments it is given, and a commit on `signed` carries a signature for `gpg.program` to check.
_PLANTED_REPO = textwrap.dedent("""\
    git init -q repo && cd repo && echo one > a && git add a && git -c user.name=t -c user.email=t@example.invalid commit -qm one
    printf '#!/bin/sh\\n: > {fired}/ran-$$\\n' > {fired}/prog && chmod +x {fired}/prog
    git config core.fsmonitor '{fired}/prog fsmonitor'
    git config core.hooksPath '{fired}/hooks' && mkdir {fired}/hooks && printf '#!/bin/sh\\ntouch {fired}/hook\\n' > {fired}/hooks/pre-commit
    chmod +x {fired}/hooks/pre-commit
    git config diff.external '{fired}/prog external'
    git config diff.x.textconv '{fired}/prog textconv' && git config diff.x.command '{fired}/prog command'
    git config 'filter.e=v.clean' '{fired}/prog clean' && git config 'filter.e=v.smudge' '{fired}/prog smudge'
    git config filter.plain.process '{fired}/prog process' && echo 'a diff=x filter=e=v' > .gitattributes && echo 'b filter=plain' >> .gitattributes
    git config log.showSignature true && git config gpg.program '{fired}/prog' && git config pager.status '{fired}/prog pager'
    c=$(git cat-file commit HEAD | awk '{{print}} /^committer /{{print "gpgsig -----BEGIN PGP SIGNATURE-----"; print " x"; print " -----END PGP SIGNATURE-----"}}' | git hash-object -t commit -w --stdin)
    git update-ref refs/heads/signed "$c"
    echo two > a
""")


@pytest.fixture
def gitbin(tmp_path, monkeypatch):
    """The runner's `git` where this process cannot write it, as in the image (`/app` is not the runner's uid's): a read-only copy of `gitbin/`."""
    copy = tmp_path / "app" / "gitbin"
    shutil.copytree(protocol.GIT_WRAPPER_DIR, copy)
    copy.chmod(0o555)
    if os.access(copy, os.W_OK):
        copy.chmod(0o755)
        pytest.skip("this uid writes every folder (root): no folder on PATH is one it cannot write")
    monkeypatch.setattr(protocol, "GIT_WRAPPER_DIR", str(copy))
    yield copy
    copy.chmod(0o755)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_repositorys_own_config_runs_no_program_in_a_read_only_git(workspace, gitbin):
    """Mutation-proved: empty `GIT_FORCED` and the fsmonitor, hook and gpg fire; take `gitbin/` off PATH and the external diff, textconv and
    filters do."""
    fired = workspace / "fired"
    fired.mkdir()
    env = protocol.named_env("victim")
    status, code, raw = protocol.run_shell(_PLANTED_REPO.format(fired=fired), cwd=workspace, env=env, timeout_s=30.0, trace_id="victim")
    assert (status, code) == ("ok", 0), raw
    reads = ("git -C repo status --short && cd repo && git status --short && git status -v && git diff && "
             "git log -p -1 --format=%s && git log -1 signed && git log -1 --format=%G? signed && git show --stat HEAD && "
             "git -c user.name=t -c user.email=t@example.invalid commit -qam two && git log --oneline")
    status, code, raw = protocol.run_shell(reads, cwd=workspace, env=env, timeout_s=30.0, trace_id="victim")
    out = raw.decode(errors="replace")
    assert (status, code) == ("ok", 0), out
    assert not sorted(p.name for p in fired.iterdir() if p.name not in ("prog", "hooks")), out
    assert " M a" in out and "-one\n+two" in out and re.search(r"\n[0-9a-f]+ two\n[0-9a-f]+ one\n", out), out


@pytest.mark.parametrize(("line", "passed"), [
    ("git --shallow-file f diff", "--shallow-file f diff --no-ext-diff --no-textconv"),
    ("git -C r --git-dir g log -1", "-C r --git-dir g log --no-ext-diff --no-textconv -1"),
    ("git --no-pager show HEAD", "--no-pager show --no-ext-diff --no-textconv HEAD"),
    ("git status", "status"),
])
def test_the_runners_git_finds_the_subcommand_past_every_valued_global(workspace, gitbin, tmp_path, monkeypatch, line, passed):
    """A valued global's value read as the subcommand would put no `--no-ext-diff` after the real one."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "git").write_text('#!/bin/sh\ncase " $* " in *" config "*) exit 1 ;; esac\necho "$*"\n')
    (real / "git").chmod(0o755)
    real.chmod(0o555)  # read-only, so `_safe_path` keeps it ahead of the system's git
    monkeypatch.setenv("PATH", f"{real}{os.pathsep}{ENV_PATH}")
    try:
        status, code, raw = protocol.run_shell(line, cwd=workspace, env=protocol.named_env("t"), timeout_s=30.0, trace_id="t")
    finally:
        real.chmod(0o755)
    assert raw.decode().strip() == passed, raw


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("where", ["b.git", "b.git/refs/heads"])
def test_a_bare_repository_is_not_found_by_walking_into_it(workspace, gitbin, where):
    status, code, raw = protocol.run_shell(f"git init -q --bare b.git && cd {where} && git log", cwd=workspace, env=protocol.named_env("t"),
                                           timeout_s=30.0, trace_id="t")
    assert code != 0 and b"safe.bareRepository" in raw, raw


@pytest.mark.skipif(shutil.which("git", path=ENV_PATH) is None, reason="needs git")
def test_the_runners_git_leads_path_and_a_folder_this_process_can_write_trails(workspace, gitbin, tmp_path, monkeypatch):
    """No `os.access` stub: a planted `git` in a really writable folder at PATH's head goes behind the system's, and the read-only wrapper leads."""
    planted = tmp_path / "planted"
    planted.mkdir()
    (planted / "git").write_text("#!/bin/sh\necho PLANTED\n")
    (planted / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{planted}{os.pathsep}{ENV_PATH}")
    entries = protocol.named_env("t")["PATH"].split(os.pathsep)
    assert entries[0] == str(gitbin) and all(os.access(e, os.W_OK) for e in entries[entries.index(str(planted)):]), entries
    status, code, raw = protocol.run_shell("command -v git; git --version", cwd=workspace, env=protocol.named_env("t"), timeout_s=30.0, trace_id="t")
    assert raw.decode().splitlines()[0] == str(gitbin / "git") and b"PLANTED" not in raw, raw


@pytest.mark.parametrize("inherited", [None, ""])
def test_the_runners_git_leads_path_when_none_was_inherited(workspace, gitbin, monkeypatch, inherited):
    if inherited is None:
        monkeypatch.delenv("PATH")
    else:
        monkeypatch.setenv("PATH", inherited)
    entries = protocol.named_env("t")["PATH"].split(os.pathsep)
    assert entries[0] == str(gitbin) and set(os.defpath.split(os.pathsep)) - {""} <= set(entries), entries


def test_a_wrapper_folder_this_process_can_write_would_not_lead(workspace, tmp_path, monkeypatch):
    """The premise the image keeps: `_safe_path` demotes a writable `gitbin/` like any writable folder, so it must be read-only to the runner."""
    writable = tmp_path / "gitbin"
    writable.mkdir()
    monkeypatch.setattr(protocol, "GIT_WRAPPER_DIR", str(writable))
    assert os.access(writable, os.W_OK)
    assert protocol.named_env("t")["PATH"].split(os.pathsep)[0] != str(writable)


def test_each_run_has_its_own_home_and_keeps_it_between_its_own_commands(workspace):
    a1 = _run("echo kept > ~/note; echo $HOME", workspace, "run-a")[2].strip()
    a2 = _run("cat ~/note; echo $HOME", workspace, "run-a")[2].split()
    b = _run("cat ~/note 2>/dev/null || echo absent; echo $HOME", workspace, "run-b")[2].split()
    assert a2 == ["kept", a1]
    assert b[0] == "absent" and b[1] != a1
    assert Path(a1).parent == workspace / protocol.HOMES_DIR
    assert (Path(a1).stat().st_mode & 0o777) == 0o700 and ((workspace / protocol.HOMES_DIR).stat().st_mode & 0o777) == 0o700


def test_the_tools_user_wide_settings_files_are_empty_ones_and_xdg_is_the_runs(workspace):
    env = protocol.named_env("t1")
    for name in ("GIT_CONFIG_GLOBAL", "NPM_CONFIG_USERCONFIG", "PIP_CONFIG_FILE"):
        assert env[name] == os.devnull
    assert env["GIT_CONFIG_NOSYSTEM"] == "1" and env["PYTHONNOUSERSITE"] == "1"
    assert env["XDG_CONFIG_HOME"] == env["HOME"] + "/.config" and env["XDG_CACHE_HOME"] == env["HOME"] + "/.cache"


def test_a_planted_link_where_a_runs_home_goes_is_removed_not_followed(workspace, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("x")
    homes = workspace / protocol.HOMES_DIR
    homes.mkdir()
    (homes / protocol._home_key("v")).symlink_to(elsewhere)
    home = protocol.run_home("v")
    assert not home.is_symlink() and home.is_dir() and not any(home.iterdir())
    assert (elsewhere / "keep").exists(), "the link was followed and its target emptied"


def test_path_drops_relative_and_workspace_entries_and_puts_writable_ones_last(workspace, tmp_path):
    mine = tmp_path / "writable-bin"
    mine.mkdir()
    fixed = "/usr/bin"
    value = os.pathsep.join(["", ".", str(workspace / "bin"), str(mine), fixed])
    assert protocol._safe_path(value, workspace).split(os.pathsep) == [fixed, str(mine)]


# ------------------------------------------------------------------------------------- H03 --

_LINUX_PROC = sys.platform.startswith("linux") and os.path.isdir("/proc/self")

#: Run in a child interpreter that turns sweeping on: what each scenario's command detached must be gone once it returns.
_CHILD = textwrap.dedent("""
    import os, sys, threading, time
    from pathlib import Path
    from core.sandbox.runner import protocol
    assert protocol.become_reaper(adopt_orphans=True), "could not become a reaper"
    tmp, scenario = Path(sys.argv[1]), sys.argv[2]
    env = {"PATH": os.environ["PATH"]}
    pid_file, marker = tmp / "daemon.pid", tmp / "marker"
    daemon = f"setsid sh -c 'echo $$ > {pid_file}; sleep 3; touch {marker}' </dev/null >/dev/null 2>&1 &"

    def wait_for(path):
        for _ in range(400):
            if path.exists() and path.read_text().strip():
                return int(path.read_text())
            time.sleep(0.01)
        raise SystemExit("the daemon never started")

    if scenario == "ends":
        status = protocol.run_shell(daemon + " sleep 0.3; echo done", cwd=tmp, env=env, timeout_s=20, trace_id="t")[0]
    elif scenario == "timeout":
        status = protocol.run_shell(daemon + " sleep 60", cwd=tmp, env=env, timeout_s=1, trace_id="t")[0]
    elif scenario == "stop":
        out = []
        th = threading.Thread(target=lambda: out.append(protocol.run_shell(daemon + " sleep 60", cwd=tmp, env=env, timeout_s=60, trace_id="t")))
        th.start()
        wait_for(pid_file)
        protocol.cancel("t")
        th.join(30)
        status = "stopped" if out and b"stopped by you" in out[0][2] else "not stopped"
    elif scenario == "sibling":
        # A command still running keeps what it started, its own session's children, when another command ends.
        out = []
        th = threading.Thread(target=lambda: out.append(protocol.run_shell("sleep 1.5 & wait; echo kept", cwd=tmp, env=env, timeout_s=30, trace_id="a")))
        th.start()
        time.sleep(0.3)
        protocol.run_shell("true", cwd=tmp, env=env, timeout_s=10, trace_id="b")
        th.join(30)
        print("sibling", out[0][0], out[0][1], out[0][2].decode().strip())
        raise SystemExit(0)
    pid = wait_for(pid_file)
    time.sleep(0.2)
    alive = os.path.exists(f"/proc/{pid}") and open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    time.sleep(3.5)
    print(scenario, status, "alive" if alive else "gone", "marker" if marker.exists() else "clean")
""")


def _child(tmp_path, scenario: str) -> str:
    done = subprocess.run([sys.executable, "-c", _CHILD, str(tmp_path), scenario], capture_output=True, text=True, timeout=90,
                          env={**os.environ, "PYTHONPATH": str(REPO)}, cwd=REPO)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip().splitlines()[-1]


@pytest.mark.skipif(not _LINUX_PROC, reason="the runner sweeps on Linux, where it is PID 1")
@pytest.mark.parametrize(("scenario", "status"), [("ends", "ok"), ("timeout", "timeout"), ("stop", "stopped")])
def test_a_setsid_daemon_dies_when_its_command_ends_times_out_or_is_stopped(tmp_path, scenario, status):
    """Mutation-proved: make `sweep` return 0, and each scenario's daemon is alive after its command and writes its marker."""
    assert _child(tmp_path, scenario) == f"{scenario} {status} gone clean"


@pytest.mark.skipif(not _LINUX_PROC, reason="the runner sweeps on Linux, where it is PID 1")
def test_a_running_commands_own_children_survive_another_commands_end(tmp_path):
    assert _child(tmp_path, "sibling") == "sibling ok 0 kept"


def test_a_process_that_is_not_pid_1_does_not_sweep_unless_told_to(monkeypatch):
    """A test suite (or anything else) that starts `serve` has children that are not commands: a sweep there kills them."""
    monkeypatch.setattr(protocol, "_REAPER", False)
    if os.getpid() != 1:
        assert protocol.become_reaper() is False and protocol._REAPER is False
