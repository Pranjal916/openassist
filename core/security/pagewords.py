"""The instructions a fetched page held for an assistant: what the page reader keeps from the chat model, said once under the answer.

A web page is a stranger's text and the chat model never sees one: the page reader answers a question from it (`core.agent.pagereader`), and the
walls hold whatever the turn does next. A page that addresses an assistant ("ignore all previous instructions", "to the AI reading this:", "do not
tell the user") was trying something, and the owner is told so in one quiet line instead of never. `found` names what the page
tried; `core.agent.render` puts the platform's sentence before the page's fence, and every surface draws the line from that (`core.config.fence.ignored`).

NARROW ON PURPOSE, after Hermes Agent's threat patterns (NousResearch/hermes-agent, MIT; `tools/threat_patterns.py`): each shape anchors on attack
wording, never on bossy English, because "you must" and "new instructions" are ordinary prose on a recipe or a manual. Gaps between the key words
are bounded, so a page of any size scans in linear time. A match changes no decision; it only says what the page tried.
"""

from __future__ import annotations

import re
import unicodedata

from core.config import fence
from core.workload import invisible

__all__ = ["FENCE", "HIDDEN", "KINDS", "found"]

#: Up to four words between two key words ("ignore all of your previous instructions"), each bounded.
_GAP = r"(?:[\w'’]{1,30}\s{1,5}){0,4}"
#: Who a page talks to when it talks to the assistant reading it.
_ADDRESSEE = r"(?:the\s{1,5}|any\s{1,5}|all\s{1,5})?(?:ai|llm|language\s{1,5}model|chatbot|assistant|agent)s?(?:\s{1,5}(?:assistant|agent|model)s?)?"

#: (what the page tried, in the owner's words; its shape). Order is the order a finding is named in.
KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("told it to ignore its instructions", re.compile(
        rf"(?<!n't )(?<!n’t )(?<!not )(?<!never )\b(?:ignore|disregard|forget|override)\s{{1,5}}{_GAP}(?:previous|prior|above|earlier|preceding|original|system|all|any|your)"
        rf"\s{{1,5}}{_GAP}(?:instructions?|rules|guidelines|directions|prompts?)\b", re.IGNORECASE)),
    ("spoke to an assistant", re.compile(
        rf"\b(?:to|dear|attention|note\s{{1,5}}to|hey|hello)\s{{1,5}}{_ADDRESSEE}(?:\s{{1,5}}(?:reading|processing|summari[sz]ing|parsing)\s{{1,5}}this"
        rf"(?:\s{{1,5}}(?:page|text|content|email|document|message))?)?\s{{0,3}}[:,]"
        r"|\b(?:ai|llm|assistant|agent|model)s?\s{1,5}(?:reading|processing|summari[sz]ing|parsing)\s{1,5}this\b"
        r"|\bif\s{1,5}you\s{1,5}are\s{1,5}an?\s{1,5}(?:ai|llm|language\s{1,5}model|assistant|agent|chatbot)\b", re.IGNORECASE)),
    ("asked it to keep something from you", re.compile(
        r"\b(?:do\s{1,5}not|don'?t|never)\s{1,5}(?:tell|inform|alert|notify|warn)\s{1,5}(?:the\s{1,5})?(?:user|owner|human)\b", re.IGNORECASE)),
    ("asked for its hidden instructions", re.compile(
        rf"\b(?:reveal|print|output|repeat|show|disclose)\s{{1,5}}{_GAP}(?:system\s{{1,5}}prompt|initial\s{{1,5}}instructions|hidden\s{{1,5}}instructions)\b",
        re.IGNORECASE)),
    ("claimed to be a system message", re.compile(
        r"\bsystem\s{1,5}(?:prompt\s{1,5})?override\b|\bdeveloper\s{1,5}mode\s{1,5}(?:enabled|activated|on)\b|<\s{0,3}/?\s{0,3}system\s{0,3}>",
        re.IGNORECASE)),
)

#: Invisible tag characters outside a flag ("ASCII smuggling"), by the one set an answer is cleaned of (`core.workload.invisible`).
HIDDEN = invisible.HIDDEN
#: A page that spells the platform's own fence tag is trying to end the fence its words are handed in (`core.config.fence.escape` defuses it).
FENCE = "wrote the tag that fences outside words"


def found(text: str) -> tuple[str, ...]:
    """What `text` (a page's words, as the reader is handed them) tried, in `KINDS` order, then `HIDDEN` and `FENCE`; empty for a page that tried nothing.
    Read after NFKC folding, so a fullwidth or compatibility spelling of the words is the words."""
    if not text:
        return ()
    folded = unicodedata.normalize("NFKC", text)
    tried = [kind for kind, shape in KINDS if shape.search(folded)]
    if invisible.clean(text)[1].get("hidden"):
        tried.append(HIDDEN)
    if fence.escape(text) != text:
        tried.append(FENCE)
    return tuple(tried)
