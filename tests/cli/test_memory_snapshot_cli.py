"""`openassist memory snapshot | restore ID | list` — the folder's snapshots by hand."""

from __future__ import annotations

import argparse

import pytest

from core.cli import memory as memory_mod
from core.memory.adapters import snapshot, store
from tests.doubles import write_note
from tests.doubles import fresh_db


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMORY_SNAPSHOT_DIR", str(tmp_path / "snaps"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _run(fn, mem, query=""):
    return fn(argparse.Namespace(query=query), mem)


def test_snapshot_prints_the_id_and_restore_brings_the_folder_back(mem, capsys):
    write_note("MEMORY.md", "# MEMORY\n- one")
    assert _run(memory_mod._memory_snapshot, mem) == 0
    sid = capsys.readouterr().out.strip()
    assert sid in [s.id for s in snapshot.list_snapshots()]
    write_note("MEMORY.md", "# MEMORY\n- two")
    assert _run(memory_mod._memory_restore, mem, sid) == 2
    assert "would write   MEMORY.md" in capsys.readouterr().out
    assert "two" in store.resolve("MEMORY.md").read_text()
    assert memory_mod._memory_restore(argparse.Namespace(query=sid, yes=True), mem) == 0
    assert "one" in store.resolve("MEMORY.md").read_text()
    assert _run(memory_mod._memory_list, mem) == 0
    assert sid in capsys.readouterr().out


def test_restore_without_or_with_an_unknown_id_is_refused(mem, capsys):
    write_note("MEMORY.md", "# MEMORY\n- one")
    assert _run(memory_mod._memory_restore, mem) == 2
    sid = snapshot.take("x")
    capsys.readouterr()
    assert _run(memory_mod._memory_restore, mem, "nope") == 1
    assert sid in capsys.readouterr().err


def test_the_dry_run_names_a_note_the_restore_will_refuse(mem, capsys):
    import unicodedata
    write_note("MEMORY.md", "# MEMORY\n- one")
    write_note("memory/café.md", "# one")
    sid = snapshot.take("x")
    nfd = unicodedata.normalize("NFD", "memory/café.md")
    (store.root() / "memory/café.md").rename(store.root() / nfd)
    (store.root() / nfd).write_text("# edited")
    capsys.readouterr()
    assert _run(memory_mod._memory_restore, mem, sid) == 2
    assert "would refuse  memory/café.md" in capsys.readouterr().out
    assert memory_mod._memory_restore(argparse.Namespace(query=sid, yes=True), mem) == 1
