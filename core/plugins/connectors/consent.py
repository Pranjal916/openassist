"""The one door to a consent flow, for every caller (`test_consent_door.py` holds that nothing else starts one).

hostd builds the authorize link from its manifest copy; this holds the link to exactly the scopes the owner was
shown (the card's, or the manifest's for a sync connector) and withholds any other: consent to another list is
consent to something else.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

from core.clients import hostd
from core.plugins.connectors import manifest

__all__ = ["Began", "ConsentError", "begin"]


@dataclass(frozen=True)
class Began:
    """A flow that started: where the owner's browser goes, and how long the link lives."""

    url: str
    expires_in_s: int


class ConsentError(ValueError):
    """The flow was not started or its link withheld, in a sentence that never carries the link; `code` names why
    (`no_such_consent`, `card_differs`, `scopes_beyond_card`, `link_differs`, `not_a_link`)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _differ(shown: set[str], asked: set[str]) -> str:
    """How `asked` is not `shown`: what it adds, then what it leaves out."""
    parts = []
    if asked - shown:
        parts.append(f"adds {', '.join(sorted(asked - shown))}")
    if shown - asked:
        parts.append(f"leaves out {', '.join(sorted(shown - asked))}")
    return " and ".join(parts)


def _scopes_of(query: dict[str, list[str]]) -> set[str] | None:
    """The scopes a link asks Google for, `None` if it does not say exactly once."""
    given = query.get("scope", [])
    return set(given[0].split()) if len(given) == 1 else None


def begin(slug: str, *, redirect_uri: str = "", card: Sequence[str] | None = None, scopes: Sequence[str] | None = None,
          start: Callable[..., Mapping[str, Any]] | None = None) -> Began:
    """Start consent `slug` returning to `redirect_uri` (empty: hostd's own), for the scopes the owner was shown.

    `scopes` is the owner's chosen subset, never more; the link is held to exactly it. `ConsentError` says why not;
    hostd's refusals pass through. `start` stands in for hostd's route."""
    asked = set(manifest.consent_scopes(slug))
    if not asked:
        raise ConsentError("no_such_consent", f"{slug} has no consent manifest, so there is nothing to consent to.")
    shown = asked if card is None else set(card)
    if shown != asked:
        raise ConsentError("card_differs", f"The consent for {slug} no longer asks for the scopes the card showed: it {_differ(shown, asked)}, so nothing was started.")
    if scopes is not None:
        chosen = set(scopes)
        if not chosen or chosen - shown:
            raise ConsentError("scopes_beyond_card", f"A sign-in for {slug} may ask for part of what the card showed and nothing else: "
                               + (f"it {_differ(shown, chosen)}." if chosen else "it names no scope."))
        shown = chosen
    ordered = None if scopes is None else [scope for scope in manifest.consent_scopes(slug) if scope in shown]
    answer = (start or hostd.connector_start)(slug, redirect_uri=redirect_uri, **({} if ordered is None else {"scopes": ordered}))
    try:
        url, expires = answer["url"], int(answer.get("expires_in_s") or 0)
    except (KeyError, TypeError, ValueError, AttributeError):
        url, expires = None, 0
    if not isinstance(url, str) or not url:
        raise ConsentError("not_a_link", "hostd's answer was not a consent link.")
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:                           # a bracket it cannot close, too many fields: a string, but not a link
        raise ConsentError("not_a_link", "hostd's answer was not a consent link.") from None
    if "include_granted_scopes" in query:        # the scopes may be the card's and the grant still grow past them: this is how
        raise ConsentError("link_differs", f"hostd's link for {slug} asks Google to carry earlier grants along (include_granted_scopes), "
                                           "so it was not handed out.")
    given = _scopes_of(query)
    if given != shown:
        raise ConsentError("link_differs", f"hostd's link for {slug} does not ask for the scopes shown: it {_differ(shown, given or set())}, so it was not handed out.")
    return Began(url, expires)
