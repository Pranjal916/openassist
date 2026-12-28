"""The instance seam: one instance, and no way to half-configure it."""

from __future__ import annotations

from pathlib import Path

import pytest

from core import profile as profile_mod
from tests.doubles import fresh_db


@pytest.fixture(autouse=True)
def _clean_profile():
    """Hermetic: `apply()` writes to the real `os.environ`, and pytest does not undo that."""
    import os

    managed = ["OPENASSIST_DATA_DIR", "OPENASSIST_PORT", "OPENASSIST_SCHEDULER",
               "OPENASSIST_GATEWAY_ADDR", "OPENASSIST_GATEWAY_URL",
               *profile_mod._DERIVED]
    before = {key: os.environ.get(key) for key in managed}

    def restore():
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    profile_mod.reset(forget_published=True)
    yield
    restore()
    profile_mod.reset(forget_published=True)


def _resolve(**environ: str) -> profile_mod.Profile:
    """Resolve against an explicit environment — never the real one."""
    return profile_mod.resolve(environ=environ)


def test_no_environment_at_all_is_a_self_contained_instance():
    """A fresh clone with no env resolves everything from ONE data dir OUTSIDE ITSELF."""
    p = _resolve()
    from core import datadir

    assert p.data_dir == datadir.default_data_dir(), (
        f"an unnamed checkout resolved {p.data_dir}, not the shared default — two checkouts "
        f"would then disagree about where one instance's state lives")
    assert not p.data_dir.is_relative_to(datadir.checkout_root()), (
        f"an unnamed checkout resolved {p.data_dir}, INSIDE the checkout — the repository "
        f"folder is source only and `git clean` must be free to touch it")
    assert p.data_dir.is_absolute(), 'the default resolved a RELATIVE data dir'
    assert p.scheduler_enabled is False, (
        "an unnamed clone would start running scheduled jobs against whatever it resolved")
    assert p.db == p.data_dir / "openassist.db"
    assert p.memory_dir == p.data_dir / "memory"
    assert p.proposals_dir == p.data_dir / "proposals"
    assert p.audit_dir == p.data_dir / "audit"
    assert p.port == 8000
    assert p.gateway_addr == "127.0.0.1:8788"


def test_the_default_directory_is_a_new_one_and_not_the_old_instance_s():
    """`~/.openassist/data`, outside every checkout, and that is the whole point."""
    p = _resolve()
    from pathlib import Path as _Path

    assert p.data_dir == _Path("~/.openassist/data").expanduser(), (
        f"the default data directory is {p.data_dir}, which is not the fresh one — if it "
        f"is inside a checkout's `./data` it is the previous instance's vault, brains and "
        f"database")


def test_half_set_env_is_impossible_under_a_profile():
    """The bug this module exists for: OPENASSIST_DATA_DIR set, OPENASSIST_DB forgotten."""
    p = _resolve(OPENASSIST_DATA_DIR="/tmp/other")
    assert p.data_dir == Path("/tmp/other")
    assert p.db == Path("/tmp/other/openassist.db")
    assert p.memory_dir == Path("/tmp/other/memory")
    assert p.proposals_dir == Path("/tmp/other/proposals")
    assert p.audit_dir == Path("/tmp/other/audit")


def test_naming_both_gets_both_because_explicit_always_wins():
    p = _resolve(OPENASSIST_DATA_DIR="/tmp/other", OPENASSIST_DB="/tmp/elsewhere/x.db")
    assert p.data_dir == Path("/tmp/other")
    assert p.db == Path("/tmp/elsewhere/x.db")
    assert p.memory_dir == Path("/tmp/other/memory")  # still follows the data dir
    assert "OPENASSIST_DB" in p.overrides


def test_a_real_env_var_outranks_the_default():
    p = _resolve(OPENASSIST_PORT="9999", OPENASSIST_GATEWAY_ADDR="127.0.0.1:9898")
    assert p.port == 9999
    assert p.gateway_addr == "127.0.0.1:9898"
    assert p.gateway_url == "http://127.0.0.1:9898"
    assert "OPENASSIST_PORT" in p.overrides
    assert "OPENASSIST_GATEWAY_ADDR" in p.overrides


def test_overrides_lists_only_what_was_actually_overridden():
    """`openassist env` printed seven overrides nobody had set."""
    assert _resolve().overrides == ()
    assert _resolve(OPENASSIST_PORT="1234").overrides == ("OPENASSIST_PORT",)


def test_apply_publishes_a_coherent_set(monkeypatch):
    for key in profile_mod._DERIVED:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("OPENASSIST_DATA_DIR", raising=False)
    import os

    applied = profile_mod.apply()
    assert os.environ["OPENASSIST_DB"] == str(applied.db)
    assert os.environ["OPENASSIST_MEMORY_DIR"] == str(applied.memory_dir)
    assert os.environ["OPENASSIST_PORT"] == str(applied.port)
    # and applying twice must not turn its own output into "operator overrides"
    assert profile_mod.apply().overrides == ()


def test_dotenv_sourced_values_lose_to_the_profile(monkeypatch, tmp_path):
    """`.env` names OPENASSIST_DB."""
    from core.util import dotenv as dotenv_mod

    env_file = tmp_path / ".env"
    env_file.write_text("OPENASSIST_DB=./data/from-dotenv.db\n")
    monkeypatch.delenv("OPENASSIST_DB", raising=False)
    monkeypatch.setattr(dotenv_mod, "_FROM_DOTENV", set())
    dotenv_mod.load(env_file)

    assert "OPENASSIST_DB" in dotenv_mod.loaded_keys()
    p = profile_mod.resolve()
    # The profile's own answer, not the file's.
    assert p.db == p.data_dir / "openassist.db"
    assert p.db.name != "from-dotenv.db"
    assert "OPENASSIST_DB" not in p.overrides


def test_the_scheduler_is_off_until_an_instance_is_told_to_own_the_clock(monkeypatch):
    """Two schedulers would each reserve the whole unattended share of one window."""
    monkeypatch.delenv("OPENASSIST_SCHEDULER", raising=False)
    profile_mod.reset()
    assert profile_mod.active().scheduler_enabled is False
    with pytest.raises(profile_mod.SchedulerDisabled) as exc:
        profile_mod.require_scheduler()
    assert "exactly one scheduler" in str(exc.value).lower()
    assert "OPENASSIST_SCHEDULER" in str(exc.value), 'a refusal that does not name the lever is a complaint'


@pytest.mark.parametrize("said", ("1", "true", "yes", "on"))
def test_the_instance_that_owns_the_clock_says_so_in_one_variable(said, monkeypatch):
    """Generous about what a shell may say for yes."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", said)
    profile_mod.reset()
    assert profile_mod.active().scheduler_enabled is True
    profile_mod.require_scheduler()  # must not raise


def test_the_guard_is_reachable_from_the_cli_and_exits_2(tmp_path, monkeypatch, capsys):
    """Exit 2 is the contract every other refusal in this system uses."""
    from core.cli import entry, owner

    def _guard_regressed(*_a, **_k):
        raise AssertionError("the daemon was constructed: the scheduler guard did not refuse")

    # Nothing bounds an in-process call, so a regressed guard must fail here, not serve.
    monkeypatch.setattr(owner, "Daemon", _guard_regressed)
    monkeypatch.delenv("OPENASSIST_SCHEDULER", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert entry.main(["schedule", "daemon"]) == 2
    err = capsys.readouterr().err
    assert "REFUSED:" in err and "exactly one scheduler" in err.lower(), err


def test_pointing_only_the_data_dir_elsewhere_does_not_move_the_database():
    """Two smoke scripts once set `OPENASSIST_DATA_DIR` at a temp directory, believed they were isolated."""
    resolved = _resolve(OPENASSIST_DATA_DIR="/tmp/somewhere-else",
                        OPENASSIST_DB="/the/instances/real.db")

    assert str(resolved.db) == "/the/instances/real.db", 'setting OPENASSIST_DATA_DIR did not redirect the database'

    # And the other half: with no override, the base DOES carry the database — which is
    # what makes the trap convincing enough to fall into.
    based = _resolve(OPENASSIST_DATA_DIR="/tmp/somewhere-else")
    assert str(based.db).startswith("/tmp/somewhere-else"), (
        "OPENASSIST_DATA_DIR no longer derives the database path at all; this test's whole "
        "subject is that it derives it EXCEPT when overridden")


def test_health_reports_which_build_is_answering(tmp_path, monkeypatch):
    """The stale-process bug becomes a queryable fact rather than a deduction."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    profile_mod.reset(forget_published=True)
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()

    with TestClient(create_app()) as client:
        body = client.get("/api/v1/health").json()
    assert "env" not in body, 'health still names an instance, and there is no instance name to be right about'
    assert len(body["build_hash"]) == 64
    assert body["version"]


def test_build_hash_changes_when_a_ui_file_changes(tmp_path):
    from core import version as version_mod

    a = tmp_path / "static"
    (a / "views").mkdir(parents=True)
    (a / "app.js").write_text("export const x = 1;\n")
    first = version_mod._hash_tree(a)

    (a / "app.js").write_text("export const x = 2;\n")
    assert version_mod._hash_tree(a) != first, "content change must change the hash"


def test_build_hash_notices_a_rename_with_identical_bytes(tmp_path):
    """A renamed view with the same contents is a different UI — the router resolves ids."""
    from core import version as version_mod

    a = tmp_path / "static"
    a.mkdir()
    (a / "chat.js").write_text("export default {id:'chat'};\n")
    before = version_mod._hash_tree(a)
    (a / "chat.js").rename(a / "chatt.js")
    assert version_mod._hash_tree(a) != before


def test_the_header_names_the_state_being_opened():
    """Every long-running command prints this."""
    header = _resolve(OPENASSIST_SCHEDULER="1", OPENASSIST_PORT="8010").header()
    assert "db=" in header
    assert "memory=" in header
    assert "port=8010" in header
    assert "scheduler=on" in header
    assert "scheduler=off" in _resolve().header()


def test_a_data_dir_override_moves_the_database_with_it(monkeypatch):
    """`test_half_set_env_is_impossible_under_a_profile` above asserts exactly this and asserts it about the
    wrong object."""
    from core.db import migrate as migrate_mod

    monkeypatch.delenv("OPENASSIST_DB", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", "/tmp/other")

    assert migrate_mod.db_path() == Path("/tmp/other/openassist.db")


def test_every_derived_path_follows_the_data_directory(monkeypatch):
    """The generalisation, and the reason `core/datadir.py` exists."""
    from core.config import routing as dial_mod
    from core.proposals import proposals as proposals_mod
    from core.tools import overlay as overlay_mod
    from core.db import migrate as migrate_mod
    from core.profile import _DERIVED
    from core.security import audit as audit_mod

    resolvers = {
        "OPENASSIST_DB": migrate_mod.db_path,
        "OPENASSIST_MEMORY_DIR": lambda: __import__(
            "core.memory.adapters.store", fromlist=["x"]).root(),
        "OPENASSIST_PROPOSALS_DIR": proposals_mod.proposals_dir,
        "OPENASSIST_AUDIT_DIR": audit_mod.audit_dir,
        "OPENASSIST_ROUTING_OVERLAY": dial_mod.overlay_path,
        "OPENASSIST_SCHEDULE_OVERLAY": lambda: overlay_mod.path_for("schedule"),
    }
    # THE SECOND RESOLVER, which is why this dict was not enough on its own.
    resolvers_second_opinion = {
        "OPENASSIST_ROUTING_OVERLAY": lambda: overlay_mod.path_for("routing"),
    }
    assert set(resolvers) == set(_DERIVED), 'every derived path needs a resolver here'

    for var in _DERIVED:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", "/tmp/other")

    for var, subpath in _DERIVED.items():
        assert resolvers[var]() == Path("/tmp/other") / subpath, f'{var} ignored the data directory'

    for var, resolve in resolvers_second_opinion.items():
        assert resolve() == Path("/tmp/other") / _DERIVED[var], (
            f"{var} has a second resolver that ignored the data directory, so the file has "
            f"two answers and only one of them is tested")


def test_naming_the_database_still_outranks_the_data_directory(monkeypatch):
    """Rule 1 beats rule 2, and it has to keep doing so."""
    from core.db import migrate as migrate_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", "/tmp/other")
    monkeypatch.setenv("OPENASSIST_DB", "/tmp/elsewhere/x.db")

    assert migrate_mod.db_path() == Path("/tmp/elsewhere/x.db")


def test_neither_override_leaves_the_default_alone(monkeypatch):
    """Anti-vacuity: with both unset this must still be the shipped default."""
    from core import datadir
    from core.db import migrate as migrate_mod

    monkeypatch.delenv("OPENASSIST_DB", raising=False)
    monkeypatch.delenv("OPENASSIST_DATA_DIR", raising=False)

    assert migrate_mod.db_path() == datadir.default_data_dir() / "openassist.db"
    # And it is still a real, absolute answer rather than the /tmp path the tests above
    # set — which is the whole of the anti-vacuity claim.
    assert migrate_mod.db_path().is_absolute()
    assert migrate_mod.db_path().name == Path(migrate_mod.DEFAULT_DB).name
    assert migrate_mod.db_path() == Path(migrate_mod.DEFAULT_DB).expanduser(), (
        f"`DEFAULT_DB` says {migrate_mod.DEFAULT_DB} and the resolver answers "
        f"{migrate_mod.db_path()} — the spelling a human reads and the path the process "
        f"opens have parted company")


def test_the_startup_fallback_and_the_profile_answer_the_same_instance(monkeypatch):
    """`core.datadir` carried its own copy of the default, and it disagreed."""
    from core import datadir

    for var in ("OPENASSIST_DATA_DIR", "OPENASSIST_DB"):
        monkeypatch.delenv(var, raising=False)

    from core.db import migrate

    assert migrate.db_path() == profile_mod.resolve(environ={}).db, (
        "the startup fallback in core/datadir.py resolves a different database than "
        "core.profile does when nothing is set — the two defaults have drifted")
    assert datadir.default_data_dir() == profile_mod.resolve(environ={}).data_dir


def test_a_derived_path_does_not_move_when_the_caller_changes_directory(monkeypatch,
                                                                       tmp_path):
    """The default was `./data` and `./` was the CALLER'S directory."""
    from core import datadir

    monkeypatch.delenv("OPENASSIST_DATA_DIR", raising=False)
    monkeypatch.delenv("OPENASSIST_TASTE_DIR", raising=False)

    here = datadir.derived("OPENASSIST_TASTE_DIR", "taste").resolve()
    monkeypatch.chdir(tmp_path)
    there = datadir.derived("OPENASSIST_TASTE_DIR", "taste").resolve()

    assert here == there, "a derived path followed the caller's working directory"
    assert tmp_path not in there.parents, "the data directory landed under the caller's cwd"

    # And an explicit variable still outranks it, relative spelling included: a caller who
    # exports a relative data directory has said something about their own cwd on purpose.
    monkeypatch.setenv("OPENASSIST_DATA_DIR", "/tmp/elsewhere")
    assert datadir.derived("OPENASSIST_TASTE_DIR", "taste") == Path("/tmp/elsewhere/taste")


def test_the_env_dump_names_the_one_thing_a_data_directory_does_not_isolate():
    """Every other row `openassist env` prints names something the data directory isolates."""
    profile_mod.reset()

    said = profile_mod.active().render()

    assert "vault" in said, "the credential boundary is still not on the dump"
    assert "SHARED" in said, 'it is listed without saying it is shared, which reads like one more isolated path'
    assert "data" in said and "db" in said


def test_the_env_dump_survives_a_boundary_it_cannot_resolve(monkeypatch):
    """This is the command a person runs when something is already confusing."""
    from core.clients import hostd as hostd_client

    profile_mod.reset()
    monkeypatch.setattr(hostd_client, "base_url",
                        lambda: (_ for _ in ()).throw(RuntimeError("no")))

    assert "cannot resolve" in profile_mod.active().render()
