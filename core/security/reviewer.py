"""What the tool-call reviewer must give for a challenge to count, and which model it runs on.

A CHALLENGE NEEDS A READABLE REASON. A reviewer that answers `CHALLENGE: the` has said nothing
a model can revise against or a person can weigh, and it sent good web calls back to the model
(the weather question went unanswered). `reason_problem` is the one test: empty, a placeholder,
or fewer than `min_words()` words is a problem, and a challenge with a problem is discarded by
`critic.review` into `unavailable` carrying the problem, so the call follows the ordinary policy
(an approval still asks; nothing is auto-allowed).

TWO SETTINGS. `OPENASSIST_REVIEWER_MIN_WORDS` (default 5) is clamped to the policy bound
`agent.max_reviewer_min_words` when the file carries one. The reviewer's model is the owner's setting
(`models.reviewer`, on Settings > Safety) when he has turned it, else `OPENASSIST_REVIEWER_MODEL`, else the
run's own chain: `chain` or `<slug>/<model>`. A value that does not parse raises `ReviewerConfigError`
naming the key; a stored one that has gone bad is the chain, with a log line.
"""

from __future__ import annotations

import logging
import os
import re

from core.security import rails
from core.tools import overlay as overlay_mod

__all__ = ["MIN_WORDS_ENV", "MODEL_ENV", "MODEL_KEY", "MIN_WORDS_KEY", "DEFAULT_MIN_WORDS", "CHAIN",
           "ReviewerConfigError", "min_words", "reason_problem", "model_pick", "env_default", "validate"]

MIN_WORDS_ENV = "OPENASSIST_REVIEWER_MIN_WORDS"
MIN_WORDS_KEY = "max_reviewer_min_words"
MODEL_ENV = "OPENASSIST_REVIEWER_MODEL"
#: The owner's lever (`core.tools.rolelevers`), kept in the routing overlay as `models.reviewer`.
MODEL_KEY = "models.reviewer"
DEFAULT_MIN_WORDS = 5
CHAIN = "chain"

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'_./:-]*")
#: What parse() fills in when the reply had a verdict word and nothing after it.
_PLACEHOLDER = re.compile(r"^\W*(no reason( given)?|none|n/?a|unknown|\.\.\.)\W*$", re.I)


class ReviewerConfigError(ValueError):
    """A reviewer setting or its policy bound is unusable; the message names the key."""


_log = logging.getLogger(__name__)


def min_words(*, strict: bool = True) -> int:
    """The minimum words a challenge's reason needs. `strict=False` (the call-time reader)
    answers the default with a log line when the setting or its bound has gone bad."""
    try:
        return _min_words()
    except ReviewerConfigError as exc:
        if strict:
            raise
        _log.warning("reviewer minimum unusable, using the default: %s", exc)
        return DEFAULT_MIN_WORDS


def _min_words() -> int:
    try:
        bound = rails.agent_optional_positive_int(MIN_WORDS_KEY)
    except rails.PolicyKeyError as exc:
        raise ReviewerConfigError(str(exc)) from exc
    raw = os.environ.get(MIN_WORDS_ENV)
    if raw is None or raw == "":
        value = DEFAULT_MIN_WORDS
    else:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value < 1:
            raise ReviewerConfigError(f"{MIN_WORDS_ENV}={raw!r} must be a whole number, at least 1")
    return min(value, bound) if bound else value


def reason_problem(reason: str) -> str | None:
    """Why a challenge's reason does not count, or None when it does."""
    text = (reason or "").strip()
    if not text or _PLACEHOLDER.match(text):
        return "it gave no reason"
    need = min_words(strict=False)
    found = len(_WORD.findall(text))
    if found < need:
        return f"its reason has {found} word{'s' if found != 1 else ''}, fewer than the {need} required"
    return None


def model_pick(*, strict: bool = True) -> tuple[str, str] | None:
    """`(slug, model)` when the owner named the reviewer's model; None for the run's chain
    (also, with a log line, for a value that has gone bad when `strict=False`)."""
    try:
        return _model_pick()
    except ReviewerConfigError as exc:
        if strict:
            raise
        _log.warning("reviewer model unusable, using the run's chain: %s", exc)
        return None


def _owner_pick() -> str:
    """What the owner stored on the lever; empty when they have not turned it. The overlay holds only a departure from the default, so `chain` is stored
    only against an environment that names a model."""
    held = overlay_mod.read("routing").get("models")
    value = held.get("reviewer") if isinstance(held, dict) else None
    return value.strip() if isinstance(value, str) else ""


def env_default() -> str:
    """The lever's default: `OPENASSIST_REVIEWER_MODEL` as set, else `chain`. What the Settings row shows while the owner has not turned it."""
    return (os.environ.get(MODEL_ENV) or "").strip() or CHAIN


def _model_pick() -> tuple[str, str] | None:
    owner = _owner_pick()
    raw, where = (owner, MODEL_KEY) if owner else (env_default(), MODEL_ENV)
    if raw.lower() == CHAIN:
        return None
    slug, _, model = raw.partition("/")
    if not slug or not model:
        raise ReviewerConfigError(f"{where}={raw!r} must be 'chain' or '<provider>/<model>'")
    return slug, model


def validate() -> None:
    min_words()
    model_pick()
