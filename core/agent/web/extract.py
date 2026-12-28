"""A fetched HTML page's main content as markdown, by trafilatura (Apache-2.0): one call on a string, no fetch.

Only title and date are kept from its header (`_KEPT`): the rest repeat the full address, which a reader on
another provider must not get. Its deduplication is off: no state between pages."""

from __future__ import annotations

import logging

__all__ = ["Trafilatura"]


#: trafilatura logs a page it finds nothing in as a warning; the caller falls back to the stripper, which is no fault.
logging.getLogger("trafilatura").setLevel(logging.ERROR)


#: The metadata header's keys a reader uses: the page's title, who wrote it, when, and its own one-line summary.
_KEPT = ("title", "author", "date", "description")


def _trimmed(text: str) -> str:
    """`text` with its leading `---` header cut to `_KEPT`; a text with no such header is returned as it came."""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 3)
    if end < 0:
        return text
    kept = [line for line in text[4:end].split("\n") if line.split(":", 1)[0].strip() in _KEPT]
    body = text[end + 5:]
    return ("---\n" + "\n".join(kept) + "\n---\n" + body) if kept else body.lstrip("\n")


class Trafilatura:
    def markdown(self, html: str, *, url: str = "") -> str:
        """The page's main content as markdown, or "" for none. May raise; the caller falls back to its stripper."""
        import trafilatura

        return _trimmed(trafilatura.extract(html, url=url or None, output_format="markdown", include_links=True, include_tables=True,
                                   include_comments=False, include_images=False, with_metadata=True, deduplicate=False) or "")
