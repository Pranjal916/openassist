"""A read of a synced file under `sources/` raises the run's `internet` posture in core."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import store
from core.views.reads.trace import steps_of
from core.security import posture
from tests.doubles import write_note
from tests.memory.test_claim_laundering import _call, _run_row

MAIL = "sources/gmail/1.md"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note(MAIL, "# mail\nlunch at noon\n")
    write_note("notes/x.md", "# note\n- plain — [own] you, 2026-09-20\n")
    yield conn
    conn.close()


def _flags(conn, trace):
    return tuple(conn.execute("SELECT posture_memory, posture_internet FROM runs "
                              "WHERE trace_id = ?", (trace,)).fetchone())


def _spellings():
    root = store.root()
    link = root / "notes" / "link.md"
    link.symlink_to(root / MAIL)
    return {"relative": MAIL, "dotted": "notes/../sources/gmail/1.md",
            "upper": "SOURCES/gmail/1.md", "absolute": str(root / MAIL),
            "symlink": "notes/link.md"}


def _spelling_opens_the_fixture(path: str) -> bool:
    """Only a spelling that resolves to a real file can prove the read opened it."""
    return (store.root() / path).exists()


@pytest.mark.parametrize("name", ["relative", "dotted", "upper", "absolute", "symlink"])
def test_a_sources_read_raises_internet_whatever_the_spelling(mem, name):
    path = _spellings()[name]
    _run_row(mem, "r")
    out = _call(mem, "r", "memory_read", {"path": path})
    if _spelling_opens_the_fixture(path):
        assert "lunch" in out, "the fixture must prove the read really opened the mail"
    assert _flags(mem, "r") == (1, 1)


@pytest.mark.parametrize("name", ["absolute", "symlink"])
def test_a_sources_read_by_a_spelling_the_sentinel_misses_says_both_read_after_a_fetch(mem, name):
    _run_row(mem, "r")
    _call(mem, "r", "memory_read", {"path": _spellings()[name]})
    posture.raise_flags(mem, "r", internet=True)          # the fetch's own answer, once
    assert steps_of(mem, "r")["posture"] == {"memory_and_web": "both read"}


def test_a_plain_note_read_stays_memory_only_and_a_fetch_makes_it_both(mem):
    """Control: a note outside `sources/` raises nothing for the internet."""
    _run_row(mem, "r")
    assert "plain" in _call(mem, "r", "memory_read", {"path": "notes/x.md"})
    assert _flags(mem, "r") == (0, 0), "core raises memory only for the sentinel's own answer"
    assert steps_of(mem, "r")["posture"] == {"memory_and_web": None}
    posture.raise_flags(mem, "r", memory=True)             # the sentinel's answer for the read
    assert steps_of(mem, "r")["posture"] == {"memory_and_web": None}
    posture.raise_flags(mem, "r", internet=True)           # a fetch
    assert steps_of(mem, "r")["posture"] == {"memory_and_web": "both read"}


def test_a_child_sources_read_raises_its_parent_too(mem):
    _run_row(mem, "par")
    mem.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
                "parent_trace_id) VALUES ('kid', 't', 'ns', 'x', 'x', 1, 'ok', 'par')")
    mem.commit()
    _call(mem, "kid", "memory_read", {"path": MAIL})
    assert _flags(mem, "par") == (1, 1)
