"""BM25 over a few hundred short documents, the standard library only (no embeddings, no classifier).

A document has its OWN words (a tool's name, description and argument names) and its HOLDER's (the plugin's
name and summary). Only an own word makes a hit; a match through the holder alone is an `outer` match ("this
plugin may help").

A hit must hold the query's rarest matching word (those held by the fewest documents), so a broad word such as
`search` cannot fill the answer. Documents in groups (a plugin's tools) are searched only in the groups whose words
hold the most of the query's, so `gmail list labels` never reaches a group that holds `list` and `label` alone.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from typing import NamedTuple

__all__ = ["Result", "Index", "tokens", "weighted"]

K1, B = 1.5, 0.75
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
#: Words that carry no meaning in a tool's description or a person's question.
_STOP = frozenset("a an and the of to in for or with from on by is it this that my me all any your you".split())


def _runs(text: str):
    """The words of `text`: runs of letters and digits in any script, with the combining marks that belong inside a word (`हिन्दी` is one word and not six). An underscore, a space or
    a punctuation mark ends one, so `gmail_search` is two."""
    word: list[str] = []
    for char in text:
        if char.isalnum() or unicodedata.category(char).startswith("M"):
            word.append(char)
        elif word:
            yield "".join(word)
            word = []
    if word:
        yield "".join(word)


def tokens(text: str) -> list[str]:
    """The lowercase words of `text` in any script (NFKC first, so a decomposed `é` and a composed one are one word, and a full-width letter its plain self), split at
    punctuation, underscores and camelCase, a trailing plural `s` dropped so `issues` finds `issue`."""
    words = [w for w in _runs(_CAMEL.sub(" ", unicodedata.normalize("NFKC", text)).lower()) if any(char.isalnum() for char in w)]
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _STOP]


def weighted(*parts: tuple[str, int]) -> Counter[str]:
    """The words of each `(text, weight)` counted `weight` times, so a tool's name outweighs a word in its description."""
    found: Counter[str] = Counter()
    for text, weight in parts:
        for word in tokens(text):
            found[word] += weight
    return found


class Result(NamedTuple):
    #: The keys with an own word of the query, best first.
    hits: list[str]
    #: The keys that matched through their holder alone, in the order the index was built.
    outer: list[str]


class Index:
    """`docs` maps a key to its `(own, outer)` word counts (`weighted`), `groups` a key to its group. Built once; `search` is read-only."""

    def __init__(self, docs: Mapping[str, tuple[Counter[str], Counter[str]]], groups: Mapping[str, str] | None = None) -> None:
        self._docs = dict(docs)
        self._group = {key: (groups or {}).get(key, key) for key in self._docs}
        self._words: dict[str, set[str]] = {}
        for key, (own, outer) in self._docs.items():
            self._words.setdefault(self._group[key], set()).update(own, outer)
        self._length = {key: sum(own.values()) + sum(outer.values()) for key, (own, outer) in self._docs.items()}
        self._average = sum(self._length.values()) / len(self._docs) if self._docs else 0.0
        self._held: Counter[str] = Counter()
        for own, outer in self._docs.values():
            self._held.update(set(own) | set(outer))

    def _idf(self, word: str) -> float:
        held = self._held[word]
        return math.log(1 + (len(self._docs) - held + 0.5) / (held + 0.5))

    def search(self, query: str) -> Result:
        asked = set(tokens(query))
        covered = {group: len(asked & words) for group, words in self._words.items()}
        most = max(covered.values(), default=0)
        if not most:
            return Result([], [])
        docs = {key: doc for key, doc in self._docs.items() if covered[self._group[key]] == most}
        # Rarity is the whole index's: counted inside the chosen groups, a word every tool of a plugin holds through its
        # holder could never be the rarest, and an incidental word would gate the answer.
        matching = {word: self._held[word] for word in asked if any(word in own or word in beyond for own, beyond in docs.values())}
        fewest = min(matching.values())
        rarest = {word for word, held in matching.items() if held == fewest}
        scored: list[tuple[float, int, str]] = []
        outer: list[str] = []
        for order, (key, (own, beyond)) in enumerate(docs.items()):
            if not any(word in own or word in beyond for word in rarest):
                continue
            if not any(word in own for word in matching):
                outer.append(key)
                continue
            score = 0.0
            for word in matching:
                frequency = own[word] + beyond[word]
                if frequency:
                    norm = 1 - B + B * self._length[key] / self._average
                    score += self._idf(word) * frequency * (K1 + 1) / (frequency + K1 * norm)
            scored.append((-score, order, key))
        return Result([key for *_, key in sorted(scored)], outer)
