"""Turning free text into an FTS5 MATCH expression, for both indexes. Imports nothing, so neither imports the other."""

from __future__ import annotations

__all__ = ["escape_fts", "query_terms", "STOPWORDS"]


#: Small and English-only, so real terms are never eaten; the last line is the agent's own utility
#: vocabulary, which would otherwise match unrelated claims every turn.
STOPWORDS: frozenset[str] = frozenset("""
a an the and or but if of to in on at for with from by as is are was were be been being
do does did doing have has had my me i you your it its this that these those what which
who whom how when where why can could should would will shall may might must about
test save note check task one two
""".split())  # noqa: SIM905 - a paragraph of words reads as one; a list literal of 66 does not


def escape_fts(query: str) -> str:
    """Turn free text into an FTS5 MATCH expression that cannot be a syntax error.

    Every token is quoted and OR-ed, so model or person input is only literal terms. Stopwords and single
    characters go, unless that leaves nothing. No words at all returns `""`, and the caller returns `[]`.
    """
    return " OR ".join(f'"{token}"' for token in query_terms(query))


def query_terms(query: str) -> list[str]:
    """The tokens `escape_fts` searches on, in order, each once."""
    tokens = [t for t in "".join(c if c.isalnum() else " " for c in query).split() if t]
    meaningful = [t for t in tokens if len(t) > 1 and t.lower() not in STOPWORDS]
    return list(dict.fromkeys(meaningful or tokens))
