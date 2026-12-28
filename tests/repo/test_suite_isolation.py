"""The suite's own hygiene: it can share a machine with a developer's own running instance."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _under(path: Path, parent: Path) -> bool:
    """Both sides resolved to absolute first, and that is not a detail."""
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def test_the_capability_cache_never_resolves_to_the_owners_data_dir(_suite_data_dir):
    """The exact path this defect travelled: `detect()` -> `load_cached` -> this resolver."""
    from core.inference import capability

    resolved = capability._resolve_cache_path()
    assert _under(resolved, _suite_data_dir), f'the suite resolved {resolved}, outside its own sandbox'


def test_the_database_never_resolves_to_the_owners_data_dir(_suite_data_dir):
    """Same act, the other consumer. `db_path()` is a function for the same reason."""
    from core.db import migrate

    assert _under(Path(migrate.db_path()), _suite_data_dir)


def test_no_resolver_lands_in_the_instances_own_data_dir():
    """The negative form, asked of the REAL resolver rather than of a hardcoded path."""
    from core import datadir
    from core.inference import capability
    from core.db import migrate

    for owners in (datadir.default_data_dir(), REPO / "data"):
        assert not _under(capability._resolve_cache_path(), owners), f'the capability cache resolved inside {owners}'
        assert not _under(Path(migrate.db_path()), owners), f'the database resolved inside {owners}'


def test_a_test_may_still_choose_its_own_data_dir(tmp_path, monkeypatch):
    """The guard must not be so broad it stops a test isolating itself further."""
    from core.inference import capability

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    assert _under(capability._resolve_cache_path(), tmp_path)


def test_the_suite_refuses_to_signal_a_process_it_did_not_spawn():
    """The signal-out-of-suite guard, pinned at last."""
    # Imported as `conftest`, not `tests.conftest`: pytest loads the file under the
    # former name, and importing it under the latter builds a SECOND module object whose
    # exception class is a different object — `pytest.raises` would then not catch what
    # the guard actually raises, and this pin would fail while the guard worked.
    from conftest import SignalledOutOfTheSuite

    with pytest.raises(SignalledOutOfTheSuite):
        os.kill(os.getpid(), 15)

    os.kill(os.getpid(), 0)


def test_the_suite_may_stop_a_process_it_really_did_spawn():
    """The other side of the same guard, and the reason it needed one."""
    import subprocess
    import sys

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        child.terminate()                       # must not raise
        child.wait(timeout=10)
    finally:
        if child.returncode is None:            # pragma: no cover - only on a hang
            child.kill()
            child.wait(timeout=5)

    assert child.returncode is not None, "the child was never actually stopped"


def _a_reaped_group_leader():
    """A child that led a group of its own and has been reaped: its pid is now free for anyone to take."""
    from tests.doubles import popen_in_own_group

    child = popen_in_own_group(["true"])
    child.wait(timeout=30)
    return child


def test_the_suite_refuses_to_signal_a_group_whose_leader_is_reaped():
    """`os.killpg` is held to the rule `os.kill` is."""
    from conftest import SignalledOutOfTheSuite

    leader = _a_reaped_group_leader()
    with pytest.raises(SignalledOutOfTheSuite):
        os.killpg(leader.pid, 9)
    os.killpg(os.getpgid(0), 0)  # signal 0 sends nothing: the liveness probe stays allowed


def test_the_suite_refuses_to_signal_a_group_it_did_not_create():
    """The other half: a group no `Popen` of ours led is refused whatever its state."""
    from conftest import SignalledOutOfTheSuite

    with pytest.raises(SignalledOutOfTheSuite):
        os.killpg(4_000_000, 15)


def test_kill_group_leaves_a_reaped_group_alone(monkeypatch):
    """`kill_group` on a child that has been reaped sends nothing at all."""
    from tests.doubles import kill_group

    leader = _a_reaped_group_leader()
    sent = []
    monkeypatch.setattr(os, "killpg", lambda *args: sent.append(args))
    kill_group(leader)
    assert sent == []


def test_communicate_in_group_kills_the_group_before_the_leader_is_reaped(monkeypatch):
    """What a stand-in leaves behind (a backgrounded `sleep`) dies with the call."""
    import subprocess
    import time

    from tests.doubles import communicate_in_group, leader_is_unreaped, popen_in_own_group

    real, seen = os.killpg, []
    leader = popen_in_own_group(["sh", "-c", "sleep 300 & echo $!"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

    def spy(pgid, sig):
        seen.append((pgid, leader_is_unreaped(pgid)))     # the kernel's answer, not `returncode`
        return real(pgid, sig)

    monkeypatch.setattr(os, "killpg", spy)
    out, _ = communicate_in_group(leader, timeout=60)
    straggler = int(out.strip())
    assert seen == [(leader.pid, True)], "the group was signalled after its leader was reaped, or not at all"
    for _ in range(200):
        try:
            os.kill(straggler, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    raise AssertionError("the backgrounded sleep outlived the call")


def test_the_dotenv_guard_runs_for_every_test(request):
    """The wiring, separately from the mechanism, because autouse is the whole claim."""
    assert "_no_dotenv_key_outlives_the_test_that_published_it" in request.fixturenames, (
        "the guard that keeps a `.env` variable from outliving the test that published it "
        "is no longer autouse, so nothing removes it and every later case in the worker "
        "inherits a machine configured behind its back")


def test_a_variable_read_from_a_file_does_not_outlive_the_test(tmp_path):
    """A `.env` key published DURING a test is gone by the end of it — the cause itself."""
    import conftest

    from core.util import dotenv

    env_file = tmp_path / ".env"
    env_file.write_text("OPENASSIST_A_KEY_ONLY_A_FILE_SET=published-by-a-file\n")
    assert "OPENASSIST_A_KEY_ONLY_A_FILE_SET" not in os.environ

    with conftest.no_dotenv_key_outlives_the_caller():
        # What `cli.main` does two frames down, before it has decided anything.
        dotenv.load(env_file)
        assert os.environ["OPENASSIST_A_KEY_ONLY_A_FILE_SET"] == "published-by-a-file", (
            "the loader stopped publishing at all, which would make this pin vacuous")

    assert "OPENASSIST_A_KEY_ONLY_A_FILE_SET" not in os.environ, (
        "a variable the process read out of a file survived the test that read it, which is "
        "how a refusal branch became unreachable for every later case in the same worker")
    assert "OPENASSIST_A_KEY_ONLY_A_FILE_SET" not in dotenv.loaded_keys(), (
        "the environment was cleaned but the register still lists the key as file-provided, "
        "so the profile module would keep treating a variable that is gone as soft")


def test_an_operator_set_variable_is_left_exactly_alone(monkeypatch):
    """The other half, and the reason this is a register and not a name prefix."""
    import conftest

    monkeypatch.setenv("OPENASSIST_A_KEY_AN_OPERATOR_SET", "from-a-real-shell")

    with conftest.no_dotenv_key_outlives_the_caller():
        assert os.environ["OPENASSIST_A_KEY_AN_OPERATOR_SET"] == "from-a-real-shell", (
            "the guard cleared a variable nobody read out of a file")

    assert os.environ["OPENASSIST_A_KEY_AN_OPERATOR_SET"] == "from-a-real-shell"


def test_no_test_starts_with_a_variable_the_checkout_file_published(tmp_path):
    """Clearing at SETUP too, which is what makes the guard undefeatable by ordering."""
    import conftest

    from core.util import dotenv

    env_file = tmp_path / ".env"
    env_file.write_text("OPENASSIST_A_KEY_FROM_BEFORE_THE_TEST=published-before-anyone-looked\n")
    dotenv.load(env_file)                       # stands in for a session-scoped publisher
    try:
        assert os.environ["OPENASSIST_A_KEY_FROM_BEFORE_THE_TEST"] == "published-before-anyone-looked"

        with conftest.no_dotenv_key_outlives_the_caller():
            assert "OPENASSIST_A_KEY_FROM_BEFORE_THE_TEST" not in os.environ, (
                "a test began with a variable the checkout's own file had put there, so its "
                "verdict depends on what ran before it rather than on what it asserts")

        assert os.environ["OPENASSIST_A_KEY_FROM_BEFORE_THE_TEST"] == "published-before-anyone-looked", (
            "the guard kept a variable it had only borrowed; a test that publishes is "
            "entitled to find the process as it left it")
    finally:
        os.environ.pop("OPENASSIST_A_KEY_FROM_BEFORE_THE_TEST", None)
        dotenv.forget("OPENASSIST_A_KEY_FROM_BEFORE_THE_TEST")
