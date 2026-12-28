"""A checkpoint never gives the owner a gender. The instruction says "the owner" and "they"; a model that still writes "his" or "she" has the word rewritten to the singular
they here. A third person the checkpoint names is rewritten too, which is still true of them, and costs a sentence that reads less naturally."""

from __future__ import annotations

import re
from types import MappingProxyType

__all__ = ["neutral"]

_PLAIN = MappingProxyType({"his": "their", "him": "them", "hers": "theirs", "himself": "themself", "herself": "themself"})
#: After "he" or "she" made "they": the verbs whose third-person form is not the plain one plus an s.
_AGREE = MappingProxyType({"is": "are", "was": "were", "has": "have", "does": "do", "isn't": "aren't", "wasn't": "weren't", "hasn't": "haven't", "doesn't": "don't"})
#: Words in -s after a subject that are not verbs, left alone.
_NOT_VERBS = frozenset({"always", "also", "sometimes", "perhaps", "thus", "has", "is", "was", "does", "this", "as", "less", "unless"})
#: A word after "her" that makes it an object ("told her that"), not a possessive ("her plan").
_AFTER_OBJECT = frozenset({"a", "an", "the", "that", "this", "to", "and", "or", "but", "about", "for", "with", "of", "in", "on", "at", "by", "from", "if", "when",
                           "what", "how", "why", "so", "know", "again", "back", "up", "down", "out", "too", "first", "later", "now", "it"})
_WORD = re.compile(r"\b(he|she|his|him|hers|himself|herself|her)\b(\s+)?([A-Za-z']+)?", re.IGNORECASE)


def _cased(word: str, like: str) -> str:
    return word[0].upper() + word[1:] if like[:1].isupper() else word


def _verb(word: str) -> str:
    """The plural form of a third-person verb after "they": `wants` -> `want`, `goes` -> `go`, `tries` -> `try`; anything that does not end like one is left."""
    low = word.lower()
    if low in _AGREE:
        return _AGREE[low]
    if low in _NOT_VERBS or not low.isalpha() or len(low) < 3 or not low.endswith("s") or low.endswith("ss") or low.endswith("us"):
        return word
    if low.endswith("ies") and len(low) > 4:
        return word[:-3] + "y"
    if low.endswith(("shes", "ches", "xes", "zes", "oes", "sses")):
        return word[:-2]
    return word[:-1]


def _swap(match: re.Match[str]) -> str:
    pronoun, space, after = match.group(1), match.group(2) or "", match.group(3) or ""
    low = pronoun.lower()
    if low in ("he", "she") and after.startswith("'") and not space:
        return _cased("they", pronoun) + ("'re" if after.lower() == "'s" else after)
    if low in ("he", "she"):
        return _cased("they", pronoun) + space + (_verb(after) if after else "")
    if low == "her":
        word = "them" if not after or after.lower() in _AFTER_OBJECT else "their"
        return _cased(word, pronoun) + space + after
    return _cased(_PLAIN[low], pronoun) + space + after


def neutral(text: str) -> str:
    """`text` with he, she, his, him, her, hers, himself and herself made the singular they, the verb after "he" or "she" agreeing."""
    return _WORD.sub(_swap, text)
