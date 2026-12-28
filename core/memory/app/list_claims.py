"""List claims by view, a page at a time: what the owner's page asks of memory.

The use case owns the view, the cursor and the page size; the store behind `ClaimSource` owns the
rows. A view lists LIVE claims, or the held lines of `PENDING-HEAD.md`: a superseded line is
history, and the change log is where the owner reads it.
"""

from __future__ import annotations

from typing import Protocol

from core.memory.domain.claimview import (
    DEFAULT_LIMIT, MAX_LIMIT, ClaimPage, ClaimView, Key, Scope, View, decode_cursor,
    encode_cursor, parse_view,
)

__all__ = ["ClaimSource", "ListClaims"]


class ClaimSource(Protocol):
    def page(self, view: View, q: str, after: Key | None, limit: int,
             scope: Scope | None = None) -> list[ClaimView]:
        """At most `limit` claims of `view` whose words match `q` ("" matches all), in falling
        `ClaimView.key` order, those below the key `after` names (all of them when it is None),
        and, given a `scope`, only those it keeps."""


class ListClaims:
    def __init__(self, source: ClaimSource) -> None:
        self._source = source

    def __call__(self, view: str = "recent", q: str = "", cursor: str | None = None,
                 limit: int = DEFAULT_LIMIT, scope: Scope | None = None) -> ClaimPage:
        """`BadViewError` or `BadCursorError` before anything is read. `cursor is not None`, not
        truthiness: an empty cursor is a malformed one."""
        parsed = parse_view(view)
        after = None if cursor is None else decode_cursor(cursor)
        size = max(1, min(limit, MAX_LIMIT))
        # The scope rides only when one is asked for: a source that predates it takes four arguments.
        rows = (self._source.page(parsed, q.strip(), after, size + 1) if scope is None
                else self._source.page(parsed, q.strip(), after, size + 1, scope))
        more = len(rows) > size
        rows = rows[:size]
        return ClaimPage(rows, encode_cursor(rows[-1]) if more else None)
