"""The URL a package's tarball is fetched from, as the plugin store pins it and the rooms broker fetches it (`docs/specs/plugins.md`).

The fetch room's network is the one host of the URL: the proxy's ACL lists exact names and no port, so the URL is `https://<host>/<path>`
and nothing else (no port, userinfo, query or fragment, and no redirect is followed). The grammar and its caps live here, once, for both
sides; the broker's parse of a fetch request is `core.rooms.domain.fetch`.
"""

from __future__ import annotations

__all__ = ["MAX_BYTES", "MAX_URL", "URL", "host_of"]

#: The most a package's tarball is: documents, skills and a few manifests are text, and the answer travels as one line of base64.
MAX_BYTES = 256 * 1024
#: The longest URL a request holds. `domain.tarball` derives the longest source from it.
MAX_URL = 450
#: `https://<exact lowercase host>/<path>`: the path has no query, fragment or dot segment, written plain or as `%2e` (a URL parser in the room
#: would read the second as the first), and the whole is at most `MAX_URL` characters. Plain groups only, so the spec's `origin` pattern and
#: its JSON schema (which has no named groups and no `\Z`) are this string; a `#` ends a segment too, since a source pins the URL with one.
URL = r"https://[a-z0-9][a-z0-9.-]{0,251}[a-z0-9](?:/(?!\.{1,2}(?:/|$|#))(?:(?!%2[eE])[A-Za-z0-9._~%@+-])*){1,32}"


def host_of(url: str) -> str:
    """The host of a URL `URL` matches."""
    return url.removeprefix("https://").partition("/")[0]
