"""What leaves the broker of a room's answer: every string without its invisible characters, struck of the room's own secret values, then filtered.

A server echoing what it holds would hand its secret to the model; the broker is the last place to take it out.
Invisible characters first (`core.workload.invisible`), so a value split by a zero-width space is the value again; then exact values (every
string, longest first); then the process's `Cleaner` for codes and sign-in links.
"""

from __future__ import annotations

import base64
import html
import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any
from urllib.parse import quote, quote_plus

from core.workload import invisible

__all__ = ["Cleaner", "MIN_LENGTH", "STRUCK", "clean", "needles", "spellings"]

#: Text in, the same text with every one-time code, sign-in link and long secret taken out, and how many of each it took.
Cleaner = Callable[[str], tuple[str, dict[str, int]]]

#: `core.tools.outputfilter.SECRET_MARKER`, which a wall holds this to: a marker the filter already wrote is inert to it.
STRUCK = "[secret removed]"
#: Shorter strings are not struck, so the vault keeps no shorter room secret (`vaultmeta.py`).
MIN_LENGTH = 8
#: What `encodeURIComponent` leaves as it is beside letters and digits: a page that puts a value in a link spells it so.
_URI_COMPONENT = "-_.!~*'()"


def spellings(value: str) -> set[str]:
    """`value` as an echo may spell it: URL-encoded, HTML-escaped (named and numbered quotes), and base64 (standard and
    URL-safe, padded or not, at each of three byte offsets' stable core)."""
    escaped = html.escape(value, quote=True)
    found = {quote(value, safe=""), quote(value, safe=_URI_COMPONENT), quote_plus(value, safe=_URI_COMPONENT), escaped,
             html.escape(value, quote=False), escaped.replace("&quot;", "&#34;").replace("&#x27;", "&#39;")}
    data = value.encode()
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        padded = encode(data).decode()
        found.update((padded, padded.rstrip("=")))
        for k in range(3):
            found.add(encode(b"\0" * k + data).decode()[-(-8 * k // 6):8 * (k + len(data)) // 6])
    return found - {value}


def needles(values: Iterable[str]) -> tuple[str, ...]:
    """Each value handed to the room (an OAuth document's fields included), also as JSON-in-a-string and in every
    `spellings` form, longest first."""
    found: set[str] = set()
    for value in values:
        found.add(value)
        try:
            document = json.loads(value)
        except ValueError:
            continue
        token = document.get("access_token") if isinstance(document, Mapping) else None
        if isinstance(token, str):
            found.add(token)
    for one in tuple(found):
        found.update(json.dumps(one, ensure_ascii=ascii_)[1:-1] for ascii_ in (True, False))
        found.update(spellings(one))
    return tuple(sorted((n for n in found if len(n) >= MIN_LENGTH), key=len, reverse=True))


def clean(value: Any, struck: tuple[str, ...], strip: Cleaner, hits: dict[str, int]) -> Any:
    """`value` with every string of it cleaned; `hits` counts by class what was taken out."""
    if isinstance(value, str):
        value, unseen = invisible.clean(value)       # BEFORE the strike: a secret split by U+200B must still be found whole
        for name, count in unseen.items():
            hits[name] = hits.get(name, 0) + count
        for secret in struck:
            if secret in value:
                hits["secret"] = hits.get("secret", 0) + value.count(secret)
                value = value.replace(secret, STRUCK)
        value, found = strip(value)
        for name, count in found.items():
            hits[name] = hits.get(name, 0) + count
        return value
    if isinstance(value, list):
        return [clean(item, struck, strip, hits) for item in value]
    if isinstance(value, dict):
        return {clean(key, struck, strip, hits): clean(item, struck, strip, hits) for key, item in value.items()}
    return value
