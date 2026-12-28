"""What the on-machine Ollama will really hold, read from the daemon itself.

A daemon with less context than `agent.local_window_tokens` silently answers the tail of a longer request, so
the guard trusts the smaller (`core.inference.window`). The number is `context_length` from `GET /api/ps`
via hostd, never invented: a loaded model's own; unloaded, none (`unconfirmed`); unreadable daemon, none
and a warning. Reads are kept `READ_FOR_S`, failures `FAILED_FOR_S`.
"""

from __future__ import annotations

import functools
import logging
import threading
import time

from core.config.roles import LOCAL_PROVIDER_SLUG
from core.inference import sdk, sdk_openai

__all__ = ["context_of", "unconfirmed", "forget", "READ_FOR_S", "FAILED_FOR_S"]

_log = logging.getLogger(__name__)

READ_FOR_S = 30.0
FAILED_FOR_S = 15.0
_READ_TIMEOUT_S = 5.0

_LOCK = threading.Lock()
#: slug -> (monotonic time the read goes stale, {loaded model: its context} or None when it could not be read).
_READS: dict[str, tuple[float, dict[str, int] | None]] = {}


def forget(slug: str | None = None) -> None:
    """Drop what was read, so the next ask reads again: after a model has loaded, or a setting has changed."""
    with _LOCK:
        if slug is None:
            _READS.clear()
        else:
            _READS.pop(slug, None)


def _same(a: str, b: str) -> bool:
    """Ollama names an untagged model `name:latest`."""
    return a.removesuffix(":latest") == b.removesuffix(":latest")


def _read(slug: str) -> dict[str, int] | None:
    now = time.monotonic()
    with _LOCK:
        kept = _READS.get(slug)
    if kept is not None and now < kept[0]:
        return kept[1]
    loaded, stale_in = _fetch(slug), READ_FOR_S
    if loaded is None:
        stale_in = FAILED_FOR_S
    with _LOCK:
        _READS[slug] = (now + stale_in, loaded)
    return loaded


def _fetch(slug: str) -> dict[str, int] | None:
    try:
        answer = sdk.unbilled(functools.partial(sdk_openai.loaded, slug=slug), timeout_s=_READ_TIMEOUT_S)
    except Exception as exc:                                              # noqa: BLE001
        _log.warning("%s: what Ollama has loaded could not be read (%s: %s); its window is agent.local_window_tokens, "
                     "unverified", slug, type(exc).__name__, exc)
        return None
    models, listed = answer["models"], answer["listed"]
    if listed and not models:
        _log.warning("%s: Ollama's /api/ps names %d loaded model(s) and gives no context_length for any, so this Ollama is "
                     "too old to say; its window is agent.local_window_tokens, unverified", slug, listed)
        return None
    return models


def _applies(slug: str | None) -> bool:
    return slug == LOCAL_PROVIDER_SLUG


def context_of(slug: str | None, model: str | None) -> int | None:
    """The context the daemon holds `model` with, or None when it cannot say: it is not loaded (`unconfirmed`), or the daemon
    cannot be read."""
    if not _applies(slug) or not model:
        return None
    for name, context in (_read(slug) or {}).items():
        if _same(name, model):
            return context
    return None


def unconfirmed(slug: str | None, model: str | None) -> bool:
    """Was the daemon readable and `model` not among what it has loaded? Its context is then a guess or unknown, and the check
    is made again once the model has answered (`forget`, then `context_of`)."""
    if not _applies(slug) or not model:
        return False
    loaded = _read(slug)
    return loaded is not None and not any(_same(name, model) for name in loaded)
