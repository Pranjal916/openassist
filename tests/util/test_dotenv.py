"""`core/util/dotenv.py` — the loader, and the record of what it set."""

from __future__ import annotations

import os

import pytest

from core.util import dotenv


@pytest.fixture(autouse=True)
def _clean_record(monkeypatch):
    """A fresh record per case."""
    monkeypatch.setattr(dotenv, "_FROM_DOTENV", set())
    monkeypatch.delenv("OPENASSIST_TEST_DOTENV", raising=False)


def test_a_file_sets_a_variable_and_the_record_says_so(tmp_path):
    (tmp_path / ".env").write_text("OPENASSIST_TEST_DOTENV=from-file\n")
    dotenv.load(tmp_path / ".env")
    assert os.environ["OPENASSIST_TEST_DOTENV"] == "from-file"
    assert "OPENASSIST_TEST_DOTENV" in dotenv.loaded_keys()


def test_a_real_variable_beats_the_file_and_is_not_recorded(tmp_path, monkeypatch):
    """Precedence is real environment > profile > file, so nothing checked into a config file can weaken a guard."""
    monkeypatch.setenv("OPENASSIST_TEST_DOTENV", "from-the-operator")
    (tmp_path / ".env").write_text("OPENASSIST_TEST_DOTENV=from-file\n")
    dotenv.load(tmp_path / ".env")
    assert os.environ["OPENASSIST_TEST_DOTENV"] == "from-the-operator"
    assert "OPENASSIST_TEST_DOTENV" not in dotenv.loaded_keys()


def test_forget_makes_a_key_hard(tmp_path):
    """`openassist serve --db` publishes a variable as the operator would."""
    (tmp_path / ".env").write_text("OPENASSIST_TEST_DOTENV=soft\n")
    dotenv.load(tmp_path / ".env")
    dotenv.forget("OPENASSIST_TEST_DOTENV")
    assert "OPENASSIST_TEST_DOTENV" not in dotenv.loaded_keys()


def test_the_default_path_is_the_checkout_not_the_working_directory(tmp_path, monkeypatch):
    """Anchored, because the default used to be the literal string `.env` resolved against cwd."""
    checkout = tmp_path / "checkout"
    (checkout / "frontend").mkdir(parents=True)
    (checkout / ".env").write_text("OPENASSIST_TEST_DOTENV=from-the-checkout\n")
    (checkout / "frontend" / ".env").write_text("OPENASSIST_TEST_DOTENV=from-the-subdirectory\n")
    monkeypatch.setattr(dotenv, "checkout_root", lambda: checkout)
    monkeypatch.chdir(checkout / "frontend")

    dotenv.load()
    assert os.environ["OPENASSIST_TEST_DOTENV"] == "from-the-checkout"


def test_comments_blanks_and_quotes_are_handled(tmp_path):
    (tmp_path / ".env").write_text(
        "\n# a comment\nOPENASSIST_TEST_DOTENV=\"quoted value\"\nnot-a-pair\n")
    dotenv.load(tmp_path / ".env")
    assert os.environ["OPENASSIST_TEST_DOTENV"] == "quoted value"


def test_a_missing_file_is_silence_not_an_error(tmp_path):
    dotenv.load(tmp_path / "nothing-here")
    assert dotenv.loaded_keys() == frozenset()


# merged from test_cli_env.py: How the CLI anchors the `.env` file it reads.

from core import cli as cli_mod
from core import profile as profile_mod

from core.util import dotenv as dotenv_mod

@pytest.fixture(autouse=True)
def _no_ambient_instance(monkeypatch):
    """Every case here is about resolution, so none may inherit a resolved answer — and, more importantly."""
    before = {k: v for k, v in os.environ.items() if k.startswith("OPENASSIST_")}
    monkeypatch.setattr(dotenv_mod, "_FROM_DOTENV", set())
    profile_mod.reset()
    yield
    for key in [k for k in os.environ if k.startswith("OPENASSIST_")]:
        if key not in before:
            del os.environ[key]
    os.environ.update(before)
    profile_mod.reset()


def test_a_no_ambient_instance_actually_runs_and_cleans_a_direct_environ_write(monkeypatch,
                                                                              request):
    """Pins the fixture ITSELF, not just behaviour that happens to look right."""
    assert "_no_ambient_instance" in request.fixturenames, '_no_ambient_instance is not applied to this test'

    resets: list[bool] = []
    monkeypatch.setattr(profile_mod, "reset", lambda *a, **k: resets.append(True))

    gen = _no_ambient_instance.__wrapped__(monkeypatch)
    next(gen)  # the fixture's setup half
    assert resets == [True], "the fixture did not reset the profile on entry"

    # `apply()`'s own move: write straight to `os.environ`, which is exactly what `monkeypatch` cannot see or
    # undo — the negative control this test exists to fail without the fixture's manual snapshot-and-restore.
    os.environ["OPENASSIST_TEST_AMBIENT_LEAK"] = "leaked-directly"
    with pytest.raises(StopIteration):
        next(gen)  # the fixture's teardown half
    assert resets == [True, True], "the fixture did not reset the profile on exit"
    assert "OPENASSIST_TEST_AMBIENT_LEAK" not in os.environ, (
        "a direct os.environ write during the test window survived teardown — the exact "
        "leak the missing autouse decorator let through")


def test_dotenv_is_read_from_the_checkout_not_the_working_directory(tmp_path, monkeypatch):
    """The same class of bug, in a second costume."""
    monkeypatch.setattr(dotenv_mod, "_FROM_DOTENV", set())
    monkeypatch.delenv("OPENASSIST_TEST_ANCHOR", raising=False)
    checkout = tmp_path / "checkout"
    (checkout / "frontend").mkdir(parents=True)
    (checkout / ".env").write_text("OPENASSIST_TEST_ANCHOR=from-the-checkout\n")
    # A decoy in the directory the caller is standing in. Under the old cwd-relative
    # default this is the file that would have won.
    (checkout / "frontend" / ".env").write_text("OPENASSIST_TEST_ANCHOR=from-the-subdirectory\n")

    monkeypatch.setattr(dotenv_mod, "checkout_root", lambda: checkout)
    monkeypatch.chdir(checkout / "frontend")
    try:
        cli_mod.load_dotenv()
        assert os.environ["OPENASSIST_TEST_ANCHOR"] == "from-the-checkout"
    finally:
        os.environ.pop("OPENASSIST_TEST_ANCHOR", None)

def test_a_named_path_still_wins(tmp_path, monkeypatch):
    """The parser's own tests pass a path, and the safe-write and stage paths may want to as well."""
    monkeypatch.setattr(dotenv_mod, "_FROM_DOTENV", set())
    monkeypatch.delenv("OPENASSIST_TEST_ANCHOR", raising=False)
    (tmp_path / ".env").write_text("OPENASSIST_TEST_ANCHOR=named\n")
    try:
        cli_mod.load_dotenv(tmp_path / ".env")
        assert os.environ["OPENASSIST_TEST_ANCHOR"] == "named"
    finally:
        os.environ.pop("OPENASSIST_TEST_ANCHOR", None)
