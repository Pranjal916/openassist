"""The meaning arm's store (`core.memory.adapters.vectors`)."""

from __future__ import annotations

import math
import sqlite3

import pytest

from core.db import migrate as migrations
from core.memory.adapters import index as index_mod
from core.memory.adapters import vectors
from core.memory.domain import claimid
from tests.doubles import write_note

MODEL, DIM = "toy", 3


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    conn = migrations.connect(tmp_path / "m.db")
    migrations.migrate(conn)
    yield conn
    conn.close()


def _unit(*xs: float) -> list[float]:
    norm = math.sqrt(sum(x * x for x in xs))
    return [x / norm for x in xs]


def _notes(conn):
    write_note("memory/2026-02-01.md", "# 2026-02-01\n- The mortgage autopay runs on the 3rd — [own] you, chat, 2026-02-01\n"
               "- Theo likes climbing — [own] you, chat, 2026-02-01\n- A dead fact — [own] you, chat, 2026-02-01\n")
    index_mod.reindex(conn)


def test_the_extension_loads_in_this_interpreter_and_a_connection_that_has_not_loaded_it_still_reads_the_table(mem):
    """Python's `sqlite3` must allow `load_extension` in the image: the design's one pinned risk."""
    assert vectors.availability(mem) == ""
    vectors.put(mem, [("k", _unit(1, 0, 0))], model=MODEL, dim=DIM)
    other = sqlite3.connect(mem.execute("PRAGMA database_list").fetchone()[2])
    assert other.execute("SELECT COUNT(*) FROM claim_vectors").fetchone()[0] == 1


def test_a_claim_row_carries_the_key_of_its_text_and_keeps_it_across_a_reindex(mem):
    _notes(mem)
    rows = mem.execute("SELECT text, text_key FROM claims ORDER BY line_no").fetchall()
    assert rows and all(k == claimid.text_key(t) and len(k) == 16 for t, k in rows)
    index_mod.reindex(mem, force=True)
    assert [k for _, k in mem.execute("SELECT text, text_key FROM claims ORDER BY line_no")] == [k for _, k in rows]


def test_the_texts_without_a_vector_are_the_live_claims_a_model_has_not_embedded_yet(mem):
    _notes(mem)
    todo = vectors.missing(mem, model=MODEL, dim=DIM, limit=10)
    assert {t for _, t in todo} == {"The mortgage autopay runs on the 3rd", "Theo likes climbing", "A dead fact"}
    vectors.put(mem, [(todo[0][0], _unit(1, 0, 0))], model=MODEL, dim=DIM)
    assert len(vectors.missing(mem, model=MODEL, dim=DIM, limit=10)) == 2
    assert len(vectors.missing(mem, model="other", dim=DIM, limit=10)) == 3, "another model's vectors are another set"
    assert len(vectors.missing(mem, model=MODEL, dim=DIM, limit=1)) == 1
    assert vectors.coverage(mem, model=MODEL, dim=DIM) == (1, 3)


def test_a_vector_outlives_a_reindex_and_goes_when_no_claim_says_its_text_any_more(mem):
    _notes(mem)
    for key, text in vectors.missing(mem, model=MODEL, dim=DIM, limit=10):
        vectors.put(mem, [(key, _unit(1, 1, 0))], model=MODEL, dim=DIM)
    index_mod.reindex(mem, force=True)
    assert vectors.coverage(mem, model=MODEL, dim=DIM) == (3, 3)
    write_note("memory/2026-02-01.md", "# 2026-02-01\n- Theo likes climbing — [own] you, chat, 2026-02-01\n")
    index_mod.upsert(mem, "memory/2026-02-01.md")
    assert vectors.coverage(mem, model=MODEL, dim=DIM) == (1, 1) and mem.execute("SELECT COUNT(*) FROM claim_vectors").fetchone()[0] == 3, "a write leaves the pass to prune"
    assert vectors.prune(mem) == 2
    assert vectors.coverage(mem, model=MODEL, dim=DIM) == (1, 1) and mem.execute("SELECT COUNT(*) FROM claim_vectors").fetchone()[0] == 1


def test_keeping_only_one_set_drops_every_other_model_and_width_and_says_how_many(mem):
    _notes(mem)
    keys = [k for k, _ in vectors.missing(mem, model=MODEL, dim=DIM, limit=10)]
    for model, dim in ((MODEL, DIM), (MODEL, 2), ("other", DIM)):
        vectors.put(mem, [(k, _unit(*([1.0] * dim))) for k in keys], model=model, dim=dim)
    assert vectors.keep_only(mem, model=MODEL, dim=DIM) == 6
    assert {(m, d) for m, d in mem.execute("SELECT DISTINCT model, dim FROM claim_vectors")} == {(MODEL, DIM)}
    assert vectors.keep_only(mem, model=MODEL, dim=DIM) == 0 and vectors.coverage(mem, model=MODEL, dim=DIM) == (3, 3)


def test_the_nearest_claims_by_cosine_best_first_and_a_struck_claim_is_never_one(mem):
    _notes(mem)
    by_text = {t: k for k, t in vectors.missing(mem, model=MODEL, dim=DIM, limit=10)}
    vectors.put(mem, [(by_text["The mortgage autopay runs on the 3rd"], _unit(1, 0.1, 0)), (by_text["Theo likes climbing"], _unit(0, 1, 0)),
                      (by_text["A dead fact"], _unit(1, 0, 0))], model=MODEL, dim=DIM)
    mem.execute("UPDATE claims SET struck = 1 WHERE text = 'A dead fact'")
    near = vectors.nearest(mem, _unit(1, 0, 0), model=MODEL, dim=DIM, limit=5)
    assert [h.text for h, _ in near] == ["The mortgage autopay runs on the 3rd", "Theo likes climbing"]
    assert near[0][1] > 0.99 > 0.1 > near[1][1] > -0.01, "the second number is the cosine itself"
    assert [h.text for h, _ in vectors.nearest(mem, _unit(1, 0, 0), model=MODEL, dim=DIM, limit=1)] == ["The mortgage autopay runs on the 3rd"]
    assert vectors.nearest(mem, _unit(1, 0, 0), model="other", dim=DIM, limit=5) == []
    assert vectors.nearest(mem, _unit(1, 0, 0), model=MODEL, dim=DIM, limit=5, exclude_paths=("memory/2026-02-01.md",)) == []


def test_a_vector_of_another_width_is_refused_and_never_compared(mem):
    with pytest.raises(ValueError, match="width"):
        vectors.put(mem, [("k", [1.0, 0.0])], model=MODEL, dim=DIM)
    with pytest.raises(ValueError, match="width"):
        vectors.nearest(mem, [1.0, 0.0], model=MODEL, dim=DIM, limit=1)


def test_an_interpreter_that_cannot_load_the_extension_says_why_and_the_arm_reads_none(mem, monkeypatch):
    monkeypatch.setattr(vectors, "_load", lambda conn: (_ for _ in ()).throw(vectors.ExtensionUnavailable("this interpreter's SQLite cannot load extensions")))
    assert "cannot load extensions" in vectors.availability(mem)
    assert vectors.nearest(mem, _unit(1, 0, 0), model=MODEL, dim=DIM, limit=5) == []
