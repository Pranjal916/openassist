"""The children `serve` owns — and whether anything can be running-but-not-watched again."""

from __future__ import annotations

import http.server
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace


import pytest

from core.cli import childprocs as childprocs


@pytest.fixture(autouse=True)
def _spawns_write_into_a_dir_of_their_own(tmp_path, monkeypatch):
    """A spawn mints `gateway_token` and `gateway.json` under the data directory."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OPENASSIST_GATEWAY_TOKEN_FILE", raising=False)


def _active(**over):
    base = dict(gateway_addr="127.0.0.1:8788", gateway_url="http://127.0.0.1:8788",
                scheduler_enabled=False, port=8000)
    base.update(over)
    return SimpleNamespace(**base)


def test_the_gateway_is_a_child_serve_starts(monkeypatch):
    """The defect itself: nothing started it."""
    monkeypatch.delenv("OPENASSIST_NO_GATEWAY", raising=False)
    started: list[str] = []
    monkeypatch.setattr(childprocs, "_start_one",
                        lambda child, active, *, say=print: started.append(child.key) or "started")
    outcomes = childprocs.start_all(_active(), say=lambda *_: None)
    assert "gateway" in started
    assert outcomes["gateway"] == "started"


def test_a_foreign_listener_is_refused_and_never_killed(monkeypatch, capsys, no_spawn):
    """The listener on the gateway port is Docker's port proxy."""
    killed: list[int] = []
    monkeypatch.setattr(childprocs, "_stop_listener", lambda port, **kw: killed.append(port))
    monkeypatch.setattr(childprocs, "probe_gateway",
                        lambda url, timeout_s=1.0: {"who": "foreign", "detail": "docker"})

    gateway = next(c for c in childprocs.EXPECTED if c.key == "gateway")
    outcome = childprocs._start_one(gateway, _active())

    assert "refused" in outcome
    assert killed == [], "a foreign process on our port was killed; it must only be refused"
    assert not no_spawn, "we started a second gateway behind something already listening"


def test_a_gateway_already_running_this_policy_is_adopted_not_duplicated(monkeypatch,
                                                                            no_spawn):
    """Restarting the server must not stack gateways."""
    monkeypatch.setattr(childprocs, "probe_gateway",
                        lambda url, timeout_s=1.0: {"who": "gateway", "policy_sha256": "x",
                                                    "executes": True})
    monkeypatch.setattr(childprocs, "policy_sha256", lambda: "x")
    gateway = next(c for c in childprocs.EXPECTED if c.key == "gateway")
    assert childprocs._start_one(gateway, _active()) == "adopted"
    assert not no_spawn


def test_a_gateway_that_only_answers_is_replaced_not_adopted(monkeypatch):
    """`/healthz`'s `executes` field is the only way a supervisor can tell an answering-only gateway from one
    that runs commands, and a gateway whose policy hash matches ours but leaves `executes` unset is exactly
    the state that left the local lane's shell refusing every call at `broker-unavailable` with nothing on the
    health strip naming why."""
    stopped: list[int] = []
    monkeypatch.setattr(childprocs, "_stop_listener", lambda port, **kw: stopped.append(port))
    monkeypatch.setattr(childprocs, "probe_gateway",
                        lambda url, timeout_s=1.0: {"who": "gateway", "policy_sha256": "x",
                                                    "executes": False})
    monkeypatch.setattr(childprocs, "policy_sha256", lambda: "x")
    # A hash match alone must not short-circuit the replacement — only reaching
    # `_stop_listener` and then a real spawn proves the "executes" check actually ran.
    monkeypatch.setattr(childprocs, "gateway_binary", lambda: Path(__file__))
    monkeypatch.setattr(childprocs, "_supervise", lambda *a, **kw: None)
    fake_proc = SimpleNamespace(pid=4242)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: fake_proc)

    gateway = next(c for c in childprocs.EXPECTED if c.key == "gateway")
    said: list[str] = []
    outcome = childprocs._start_one(gateway, _active(), say=said.append)

    assert stopped == [8788], "a matching hash is not enough; a non-executing gateway is replaced"
    assert outcome != "adopted"
    assert any("does not run commands" in line for line in said), 'say WHICH check failed'


def test_a_missing_binary_says_so_instead_of_failing_silently(monkeypatch, tmp_path, capsys):
    """`gateway/gateway` is git-ignored, so a freshly checked-out worktree has none until something builds it."""
    monkeypatch.setattr(childprocs, "gateway_binary", lambda: tmp_path / "not-built")
    monkeypatch.setattr(childprocs, "build_gateway_binary", lambda: None)
    monkeypatch.setattr(childprocs, "probe_gateway",
                        lambda url, timeout_s=1.0: {"who": "absent", "detail": "nothing"})
    said: list[str] = []

    gateway = next(c for c in childprocs.EXPECTED if c.key == "gateway")
    outcome = childprocs._start_one(gateway, _active(), say=said.append)

    assert outcome == "refused: binary missing"
    assert any("go build" in line for line in said), "say how to fix it"
    assert any("DENIED" in line for line in said), "say what it costs"


def test_a_child_that_dies_is_put_back(monkeypatch):
    """Child-of-serve gives transitive START only: launchd watches the server."""
    monkeypatch.setattr(childprocs, "BACKOFF_START_S", 0.01)
    monkeypatch.setattr(childprocs, "BACKOFF_MAX_S", 0.01)

    restarts: list[int] = []

    class _Dead:
        returncode = 1
        pid = 4242

        def wait(self, timeout=None):
            return 1

        def terminate(self):
            pass

    def _popen(argv, **kw):
        restarts.append(1)
        return _Dead()

    monkeypatch.setattr(subprocess, "Popen", _popen)
    gateway = next(c for c in childprocs.EXPECTED if c.key == "gateway")
    childprocs._supervise(gateway, _active(), _Dead(), say=lambda *_: None)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and len(restarts) < childprocs.MAX_RESPAWNS:
        time.sleep(0.02)
    assert restarts, "a dead child was never restarted"
    assert len(restarts) <= childprocs.MAX_RESPAWNS, "a crash loop must give up and stay red"


def test_the_off_switch_keeps_a_child_down(monkeypatch):
    """The gate runs a server; a second gateway fighting for the port during a browser
    suite is how a test run poisons the machine it runs on."""
    monkeypatch.setenv("OPENASSIST_NO_GATEWAY", "1")
    started: list[str] = []
    monkeypatch.setattr(childprocs, "_start_one",
                        lambda child, active, *, say=print: started.append(child.key) or "started")
    outcomes = childprocs.start_all(_active(), say=lambda *_: None)
    assert "gateway" not in started
    assert outcomes["gateway"].startswith("not started")


def test_the_worktree_artefact_always_wins_over_the_cache(tmp_path, monkeypatch):
    """A developer who just ran `go build` expects the thing they built to be the thing that runs."""
    repo = tmp_path / "repo"
    (repo / "gateway").mkdir(parents=True)
    (repo / "gateway" / "gateway").write_bytes(b"the one I just built")
    monkeypatch.setattr(childprocs, "_repo", lambda: repo)
    monkeypatch.setenv("OPENASSIST_GATEWAY_CACHE", str(tmp_path / "cache"))
    cached = childprocs.gateway_cached_binary()
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"a stale cached one")

    assert childprocs.gateway_binary() == repo / "gateway" / "gateway"


def test_the_cache_answers_only_when_the_worktree_has_nothing(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "gateway").mkdir(parents=True)
    monkeypatch.setattr(childprocs, "_repo", lambda: repo)
    monkeypatch.setenv("OPENASSIST_GATEWAY_CACHE", str(tmp_path / "cache"))
    cached = childprocs.gateway_cached_binary()
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"built earlier")

    assert childprocs.gateway_binary() == cached


def test_the_cache_key_changes_when_the_gateway_source_changes(tmp_path, monkeypatch):
    """Keyed by SOURCE, not by version or commit."""
    repo = tmp_path / "repo"
    (repo / "gateway").mkdir(parents=True)
    src = repo / "gateway" / "policy.go"
    src.write_text("package main\n")
    monkeypatch.setattr(childprocs, "_repo", lambda: repo)

    before = childprocs.gateway_source_sha()
    src.write_text("package main\n// a change to the enforcement path\n")
    after = childprocs.gateway_source_sha()
    src.write_text("package main\n")

    assert before != after
    assert childprocs.gateway_source_sha() == before, "the hash is not stable for one source"


def test_no_go_toolchain_degrades_to_the_loud_refusal(tmp_path, monkeypatch):
    """The build is an attempt to fix the cliff, never a new way to fail silently."""
    monkeypatch.setattr(childprocs, "_repo", lambda: tmp_path)
    monkeypatch.setenv("OPENASSIST_GATEWAY_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr("shutil.which", lambda name: None)

    assert childprocs.build_gateway_binary() is None


def test_a_colliding_non_directory_degrades_rather_than_raising(tmp_path, monkeypatch):
    """`mkdir(exist_ok=True)` still raises when the path exists as a FILE."""
    monkeypatch.setattr(childprocs, "_repo", lambda: tmp_path)
    (tmp_path / "gateway").mkdir()
    collision = tmp_path / "cache"
    collision.write_bytes(b"an orphan file where a directory should be")
    monkeypatch.setenv("OPENASSIST_GATEWAY_CACHE", str(collision))
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/go")

    assert childprocs.build_gateway_binary() is None


def test_the_gateway_is_spawned_with_a_config_file_that_turns_execute_on(tmp_path, monkeypatch):
    """The first shape of this fix pointed the gateway at the legacy `api_token` file."""
    import json

    from core import datadir
    from core.cli import childprocs as childprocs
    from core.security import gateway_client

    monkeypatch.delenv("OPENASSIST_GATEWAY_TOKEN_FILE", raising=False)
    monkeypatch.delenv("OPENASSIST_AUDIT_DIR", raising=False)
    monkeypatch.setattr(datadir, "data_root", lambda: tmp_path)

    argv = childprocs._gateway_argv(type("A", (), {"gateway_addr": "127.0.0.1:1"})())
    config_path = tmp_path / "gateway.json"
    assert argv[argv.index("-config") + 1] == str(config_path)

    settings = json.loads(config_path.read_text(encoding="utf-8"))
    assert settings["execute"] is True, "the flag that matters — off, nothing runs"
    # AND NO `sandbox` KEY. `config.go` decodes strictly, so a file naming a setting the
    # binary no longer has does not start a gateway at all — it is not an ignored line.
    assert "sandbox" not in settings, 'the launcher writes a `sandbox` key the gateway refuses to parse'
    assert settings["addr"] == "127.0.0.1:1"

    path = tmp_path / "gateway_token"
    assert settings["token_file"] == str(path)
    assert path.is_file() and (path.stat().st_mode & 0o777) == 0o600
    token = path.read_text().strip()
    assert len(token) >= 32
    assert gateway_client.bearer_headers() == {"Authorization": f"Bearer {token}"}
    assert childprocs.ensure_gateway_token().read_text().strip() == token, "a second spawn keeps the token"
    assert not (tmp_path / "api_token").exists()


def test_stop_terminates_the_respawn_not_the_original(monkeypatch):
    """`_supervise`'s watcher replaces the child on every respawn."""
    import threading

    fakes: list = []
    stopped: list = []

    class FakePopen:
        def __init__(self, *args, **kwargs):
            self.pid = 1000 + len(fakes)
            self.returncode = 0
            fakes.append(self)

        def wait(self, timeout=None):
            return self.returncode

        def terminate(self):
            stopped.append(self)

    real_thread = threading.Thread
    threads: list = []

    def capturing_thread(*args, **kwargs):
        thread = real_thread(*args, **kwargs)
        threads.append(thread)
        return thread

    monkeypatch.setattr(childprocs.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(childprocs.time, "sleep", lambda s: None)
    monkeypatch.setattr(childprocs.threading, "Thread", capturing_thread)
    monkeypatch.setattr(childprocs, "MAX_RESPAWNS", 1)
    captured: dict = {}
    # `_supervise` imports atexit inside itself, so there is no `childprocs.atexit` —
    # the patch lands on the real module's `register`.
    monkeypatch.setattr("atexit.register",
                        lambda fn: captured.setdefault("stop", fn))

    child = childprocs.Child(key="x", argv=lambda active: ["true"],
                             wanted=lambda active: True, off_switch="OPENASSIST_NO_X")
    childprocs._supervise(child, _active(), FakePopen(), say=lambda *a: None)

    threads[0].join(timeout=10)
    assert len(fakes) == 2, "the watcher did not respawn the exited child"
    captured["stop"]()

    assert stopped == [fakes[1]], 'stop terminated the original child instead of the respawn'


def test_an_invalid_json_healthz_answer_is_foreign_not_absent():
    """The probe's three-answer model is the supervisor's stranger detector: `absent` spawns, `foreign` refuses."""
    class BadJSON(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the base class names it
            body = b"this is not json"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass  # keep the probe's chatter out of the test transcript

    server = http.server.HTTPServer(("127.0.0.1", 0), BadJSON)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        answer = childprocs.probe_gateway(f"http://127.0.0.1:{port}")
    finally:
        server.shutdown()
        thread.join()

    assert answer["who"] == "foreign", f"garbage from /healthz read as {answer['who']}"


def test_the_last_respawn_is_watched_before_the_watcher_gives_up(monkeypatch):
    """The give-up line says the child will not be restarted; it must not follow a respawn nobody waited on."""
    import threading

    events: list[str] = []

    class FakePopen:
        def __init__(self, *args, **kwargs):
            self.pid, self.returncode = 1, 1
            if args:
                events.append("spawn")

        def wait(self, timeout=None):
            events.append("wait")
            return 1

        def terminate(self):
            pass

    real_thread = threading.Thread
    threads: list = []
    monkeypatch.setattr(childprocs.threading, "Thread",
                        lambda *a, **k: threads.append(real_thread(*a, **k)) or threads[-1])
    monkeypatch.setattr(childprocs.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(childprocs.time, "sleep", lambda s: None)
    monkeypatch.setattr(childprocs, "MAX_RESPAWNS", 2)
    monkeypatch.setattr("atexit.register", lambda fn: None)
    child = childprocs.Child(key="x", argv=lambda active: ["true"],
                             wanted=lambda active: True, off_switch="OPENASSIST_NO_X")
    said: list[str] = []
    childprocs._supervise(child, _active(), FakePopen(),
                          say=lambda m: (said.append(m), events.append("say"))[0])
    threads[0].join(timeout=10)

    assert events.count("spawn") == 2
    give_up = next(i for i, m in enumerate(said) if "will not be restarted" in m)
    assert said[give_up] is said[-1]
    # the last thing before the give-up line is a wait on the final child, not a spawn
    assert events[-2] == "wait" and events[-1] == "say"


def test_a_child_that_ran_healthily_between_crashes_gets_its_respawns_back(monkeypatch):
    """Six crashes weeks apart are not a crash loop."""
    import threading
    from types import SimpleNamespace

    clock, lives = {"now": 0.0}, []

    class FakePopen:
        def __init__(self, *args, **kwargs):
            if args:
                lives.append(1)
                if len(lives) > 8:
                    raise OSError("enough")
            self.pid, self.returncode = 1, 1

        def wait(self, timeout=None):
            clock["now"] += childprocs.HEALTHY_AFTER_S if len(lives) % 2 else 1.0   # every other life is a long one
            return 1

        def terminate(self):
            pass

    real_thread, threads = threading.Thread, []
    monkeypatch.setattr(childprocs.threading, "Thread",
                        lambda *a, **k: threads.append(real_thread(*a, **k)) or threads[-1])
    monkeypatch.setattr(childprocs.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(childprocs, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=lambda s: None))
    monkeypatch.setattr(childprocs, "MAX_RESPAWNS", 2)
    monkeypatch.setattr("atexit.register", lambda fn: None)
    child = childprocs.Child(key="x", argv=lambda active: ["true"], wanted=lambda active: True, off_switch="OPENASSIST_NO_X")
    said: list[str] = []
    childprocs._supervise(child, _active(), FakePopen(), say=said.append)
    threads[0].join(timeout=10)

    assert len(lives) == 9, said
    assert not any("will not be restarted" in m for m in said)
