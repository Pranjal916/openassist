"""`escape_fts`'s own contract (`core.memory.domain.fts`)."""

from core.memory.domain.fts import escape_fts


def test_a_wordless_query_returns_the_empty_string():
    assert escape_fts("") == ""
    assert escape_fts("... !!!") == ""
