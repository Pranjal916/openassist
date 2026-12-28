"""The room's client for the door: folding the guard's ledger, filing a standing task or a run's report, and
every change to memory.

The only calls the room makes to the door; it reaches the guard, credentials and model relay directly.
Same seam shape as `hostd_client` and `cell_client`: one address, one bearer, two error arms.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

__all__ = ["base_url", "courier_ingest", "file_standing_task", "file_report", "file_page", "memory_call", "WebUnavailable", "WebRefused", "WEB_URL_ENV",
           "use_bearer_override"]

#: Where the door answers, from inside the deployment. Compose sets it on the room.
WEB_URL_ENV = "OPENASSIST_WEB_URL"
DEFAULT_BASE_URL = "http://console:8080"


class WebUnavailable(RuntimeError):
    """The door could not be reached at all."""


class WebRefused(RuntimeError):
    """The door answered, and the answer was a refusal."""

    def __init__(self, message: str, *, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def base_url() -> str:
    return (os.environ.get(WEB_URL_ENV) or DEFAULT_BASE_URL).rstrip("/")


#: Set by `core.security.capability` at import: this layer may not import that one.
_bearer_override = None


def use_bearer_override(fn) -> None:
    """Let a higher layer say which bearer `_token()` prefers, ahead of the standing one."""
    global _bearer_override
    _bearer_override = fn


def _token() -> str:
    """The current turn's capability, or `""`: `/api/v1/courier/ingest` takes a live capability only, so there
    is no standing bearer to fall back to. Callers use `_require_bearer`."""
    if _bearer_override is not None:
        current = _bearer_override()
        if current:
            return current
    return ""


def _require_bearer() -> str:
    """`_token()`, or a refusal (`status=0`) BEFORE the request leaves, never an empty `Bearer ` that the
    console would answer with a misleading 401."""
    token = _token()
    if not token:
        raise WebRefused("no turn capability is in flight in this process", status=0)
    return token


def courier_ingest(*, timeout: float = 30.0) -> dict:
    """Ask the console to fold the sentinel's new audit lines. Answers what moved.

    A 429 is a refusal, not a retry: the lines keep and the next turn folds them.
    """
    call = urllib.request.Request(
        f"{base_url()}/api/v1/courier/ingest", data=b"{}", method="POST",
        headers={"Authorization": f"Bearer {_require_bearer()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            return json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise WebRefused(f"the door answered {exc.code} to the courier",
                         status=exc.code) from None
    except urllib.error.URLError as exc:
        raise WebUnavailable(f"the door is not answering at {base_url()} "
                             f"({exc.reason})") from None


def _post(path: str, fields: dict, *, timeout: float, what: str) -> dict:
    """POST `fields` to the door's courier at `path`, under the turn's capability. A refusal carries the door's own sentence (or `the door answered <status> to the <what>`); a door
    that cannot be reached at all is `WebUnavailable`."""
    call = urllib.request.Request(
        f"{base_url()}/api/v1/courier/{path}", data=json.dumps(fields).encode(), method="POST",
        headers={"Authorization": f"Bearer {_require_bearer()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            return json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        said = ""
        try:
            detail = json.loads(exc.read().decode() or "{}").get("detail")
            said = str((detail or {}).get("detail") if isinstance(detail, dict) else detail or "")
        except (ValueError, AttributeError, OSError):
            pass
        raise WebRefused(said or f"the door answered {exc.code} to the {what}", status=exc.code) from None
    except urllib.error.URLError as exc:
        raise WebUnavailable(f"the door is not answering at {base_url()} "
                             f"({exc.reason})") from None


def file_standing_task(fields: dict, *, timeout: float = 15.0) -> dict:
    """Ask the door to write one new standing task (off). Answers `{name, when_text, max_attempts}`; a refusal carries the door's sentence."""
    return _post("task", fields, timeout=timeout, what="task")


def memory_call(call: str, fields: dict, *, timeout: float = 30.0) -> dict:
    """Ask the door to make one memory change for this turn: `call` is a writing memory tool, `fields` its
    `arguments`, the call's `id` and the session's `posture`. Answers `{answer, reason}`; a refusal carries
    the door's sentence."""
    return _post("memory", {"call": call, **fields}, timeout=timeout, what="memory write")


def file_report(fields: dict, *, timeout: float = 15.0) -> dict:
    """Ask the door to file the report for a finished run's answer, if it earns one. Answers `{slug}`, the slug empty when the answer is a message and not a document."""
    return _post("report", fields, timeout=timeout, what="report")


def file_page(fields: dict, *, timeout: float = 15.0) -> dict:
    """Ask the door to keep one HTML page (`{title, html}`) in the chat of the turn this call is made under. Answers the page's record; a refusal carries the door's sentence."""
    return _post("page", fields, timeout=timeout, what="page")
