"""Ask across the documents: a full-text search over what the index holds, answered with the files it found and the words around the match. No model reads a file for this: the
index is searched, and what comes back is a list of places, each an excerpt of a stranger's text that the page draws as text. A question is turned into its words, small words
left out; every word must match, and when nothing does, any word may.
"""

from __future__ import annotations

import re
from typing import Any

from core.fileindex.domain.model import State
from core.fileindex.ports import Index

__all__ = ["LIMIT", "STOP", "find", "words"]

LIMIT = 10
MAX_QUERY = 300
STOP = frozenset(["a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from", "has", "have", "how", "i", "in", "is", "it", "its", "me", "my", "of", "on", "or", "the", "to", "was", "were", "what", "when", "where", "which", "who", "why", "with", "you", "your"])


def words(question: str) -> list[str]:
    """The words of a question that can name a document, lower-case and without the small ones, at most twelve."""
    found = [w for w in re.findall(r"\w+", question[:MAX_QUERY].lower()) if len(w) > 1 and w not in STOP]
    return list(dict.fromkeys(found))[:12]


def find(plugin: str, question: str, index: Index, indexed: int, total: int) -> dict[str, Any]:
    """`{words, hits, partial}`: the hits, best first (`path`, `name`, `kind`, `excerpt` (one line of the text around the match, empty where only the name matched)), and whether the index was still being filled."""
    terms = words(question)
    hits = index.search(plugin, terms, LIMIT)
    return {"words": terms, "partial": indexed < total,
            "hits": [{"path": f"{h.folder}/{h.rel}", "name": h.name, "kind": h.kind.value, "excerpt": " ".join(h.snippet.split()) if h.state is State.INDEXED else ""} for h in hits]}
