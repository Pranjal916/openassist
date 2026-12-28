"""A second broker on a data directory is refused before it touches anything: `reclaim` would remove the running broker's live rooms."""

from __future__ import annotations

import pytest

from core.rooms.adapters import datalock
from core.rooms.adapters import serve as serve_mod
from core.rooms.adapters.journal import FILE as JOURNAL
from core.rooms.adapters.serve import RoomsConfigError
from core.tools import outputfilter
from core.util import hops


def test_a_second_holder_of_the_directory_is_refused_until_the_first_lets_go(tmp_path):
    first = datalock.take(tmp_path / "rooms")
    with pytest.raises(datalock.BrokerRunning):
        datalock.take(tmp_path / "rooms")
    first.close()
    datalock.take(tmp_path / "rooms").close()


def test_a_directory_of_another_broker_is_not_in_the_way(tmp_path):
    with datalock.take(tmp_path / "one"), datalock.take(tmp_path / "two"):
        pass


def test_a_second_broker_fails_before_it_opens_the_journal_or_asks_the_engine(tmp_path, monkeypatch):
    where = tmp_path / "rooms"
    running = datalock.take(where)
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path / "hops"))

    def untouched(*_a, **_k):
        raise AssertionError("a second broker went on to touch the journal or the engine")

    monkeypatch.setattr(serve_mod, "SqliteJournal", untouched)
    monkeypatch.setattr(serve_mod, "engine_from", untouched)
    monkeypatch.setattr(serve_mod.Broker, "reclaim", untouched)

    with pytest.raises(RoomsConfigError, match="another broker"):
        serve_mod.serve({"OPENASSIST_ROOMS_DIR": str(where)}, clean=outputfilter.strip_secrets)

    assert not (where / JOURNAL).exists()
    running.close()
