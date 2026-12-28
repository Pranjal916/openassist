"""The door's client for the room, the same seam shape as `hostd_client`.

`hostd_client` reaches the process holding credentials, this one the process doing the work, with the same
two error arms, so a caller handles either boundary going away the same way. `core/agent/loop/relay.py` is the
one caller, for turns and scheduled occurrences alike.
"""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
import httpx

from core.util import hops

__all__ = ["base_url", "configured", "post_turn", "post_job", "post_read", "post_perform", "post_script",
           "post_resume", "stream_turn", "holds", "CellUnavailable", "CellRefused", "CellRestarting", "RESTARTING",
           "CELL_URL_ENV", "CELL_TOKEN_ENV"]

#: Where the room answers. Unset on a host on purpose: its presence is what says a room exists, so a host
#: keeps running turns in the door.
CELL_URL_ENV = "OPENASSIST_CELL_URL"
CELL_TOKEN_ENV = "OPENASSIST_CELL_TOKEN"

#: Reached only inside the deployment, where `agent` resolves.
DEFAULT_BASE_URL = "http://agent:8081"


class CellUnavailable(RuntimeError):
    """The room could not be reached at all: no route, no listener, a timeout.

    A `RuntimeError` like hostd's, so `except RuntimeError` treats both boundaries alike.
    """


class CellRestarting(CellUnavailable):
    """The agent is draining for a restart (`core.agent.loop.runbus.drain`) and started nothing: a `CellUnavailable`, so every caller
    treats it as work never taken; `str()` is the agent's sentence, and `RESTARTING` the reason the console puts beside it."""


#: The reason on the agent's 503 while it drains, as `core.runs.cancel.RESTARTING` (this layer cannot import that one).
RESTARTING = "restarting"


def _restarting(code: int, raw: str) -> CellRestarting | None:
    """The agent's drain refusal in a refused answer's body, or None for any other refusal."""
    if code != 503:
        return None
    try:
        detail = json.loads(raw).get("detail")
    except (ValueError, AttributeError):
        return None
    if isinstance(detail, dict) and detail.get("reason") == RESTARTING:
        return CellRestarting(str(detail.get("says") or "the agent is restarting for an update"))
    return None


class CellRefused(RuntimeError):
    """The room answered, and the answer was a refusal."""

    def __init__(self, message: str, *, status: int = 0, detail=None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


def base_url() -> str:
    """Where the room answers, read once from the environment."""
    return (os.environ.get(CELL_URL_ENV) or DEFAULT_BASE_URL).rstrip("/")


def configured() -> bool:
    """Whether this deployment has a room at all. The dispatch point reads this."""
    return bool(os.environ.get(CELL_URL_ENV, "").strip())


def _token() -> str:
    return os.environ.get(CELL_TOKEN_ENV, "")


def post_turn(request: dict, *, capability: str, kind: str = "chat", label: str | None = None,
              conversation_id: str | None = None, timeout: float = 30.0,
              posture: dict | None = None) -> dict:
    """Ask the room to run a turn. Answers `{trace_id, accepted}` and does not wait.

    `posture` is what the sentinel said the session had read when it minted `capability`
    (`{"memory": bool, "internet": bool}`); None sends none. `capability` is required: the console's mint for
    this turn (`core.security.turn.begin_turn`), in the body; the shared `OPENASSIST_CELL_TOKEN` bearer
    still proves the call came from the console."""
    body = json.dumps({"request": request, "kind": kind, "label": label, "posture": posture,
                       "conversation_id": conversation_id, "capability": capability}).encode()
    call = urllib.request.Request(
        f"{base_url()}/turn", data=body, method="POST",
        headers={"Authorization": f"Bearer {_token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            return json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")[:400]
        restarting = _restarting(exc.code, raw)
        if restarting is not None:
            raise restarting from None
        raise CellRefused(f"the room answered {exc.code}: {raw}",
                          status=exc.code, detail=raw) from None
    except urllib.error.URLError as exc:
        raise CellUnavailable(
            f"the room is not answering at {base_url()} ({exc.reason})") from None
    except http.client.IncompleteRead as exc:
        # A status line arrived and the body broke off: the agent may have taken the turn, so `CellRefused`
        # (may be running), not `CellUnavailable`.
        raise CellRefused(
            f"the agent answered, but its body broke off mid-read ({exc})") from None
    except http.client.HTTPException as exc:
        # `urlopen` wraps only `OSError`; a raw `BadStatusLine` means no valid answer: the turn was never
        # taken.
        raise CellUnavailable(
            f"the agent is not answering at {base_url()} ({exc})") from None


def post_job(job: str, *, trace_id: str, capability: str, kind: str = "job",
             timeout: float = 30.0) -> dict:
    """Ask the agent to run a scheduled occurrence. Answers `{trace_id, accepted}` and does not wait.
    `capability` is required, as for `post_turn`.

    The job itself is not on this wire: the agent reads its own `config/schedule.json` by name rather than
    trusting caps and task text sent over the network for an unattended run.
    """
    body = json.dumps({"job": job, "kind": kind, "trace_id": trace_id,
                       "capability": capability}).encode()
    call = urllib.request.Request(
        f"{base_url()}/job", data=body, method="POST",
        headers={"Authorization": f"Bearer {_token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            return json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")[:400]
        restarting = _restarting(exc.code, raw)
        if restarting is not None:
            raise restarting from None
        raise CellRefused(f"the agent answered {exc.code} to a job: {raw}",
                          status=exc.code, detail=raw) from None
    except urllib.error.URLError as exc:
        raise CellUnavailable(
            f"the agent is not answering at {base_url()} ({exc.reason})") from None
    except http.client.IncompleteRead as exc:
        # A status line arrived and the body broke off: the agent may have taken the turn, so `CellRefused`
        # (may be running), not `CellUnavailable`.
        raise CellRefused(
            f"the agent answered, but its body broke off mid-read ({exc})") from None
    except http.client.HTTPException as exc:
        # `urlopen` wraps only `OSError`; a raw `BadStatusLine` means no valid answer: the turn was never
        # taken.
        raise CellUnavailable(
            f"the agent is not answering at {base_url()} ({exc})") from None


def _wait(path: str, body: dict, *, what: str, timeout: float) -> dict:
    """POST `body` to the agent's `path` and WAIT for its one JSON object; `what` names the call in an error."""
    call = urllib.request.Request(
        f"{base_url()}{path}", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            found = json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")[:400]
        raise CellRefused(f"the agent answered {exc.code} to {what}: {raw}", status=exc.code, detail=raw) from None
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as exc:
        raise CellUnavailable(f"the agent is not answering at {base_url()} ({getattr(exc, 'reason', type(exc).__name__)})") from None
    except ValueError:
        raise CellRefused(f"the agent answered {what} with something that is not JSON") from None
    if not isinstance(found, dict):
        raise CellRefused(f"the agent answered {what} with something that is not an object")
    return found


def post_read(plugin: str, tool: str, args: dict, *, trace_id: str, capability: str, timeout: float = 330.0) -> dict:
    """Ask the agent to read one plugin tool for a space's watch rule, and WAIT: `{"data": {...}}` or
    `{"says": "..."}`.

    A room call is the agent's (`core.rooms.domain.grants`), so the console pushes the read here under its own
    mint (`capability`, in the body). The wait covers a room start (180 s) and a call (120 s). Only names are
    on this wire: the agent reads its own copy of the plugin's files and asks the sentinel itself."""
    return _wait("/read", {"plugin": plugin, "tool": tool, "args": args, "trace_id": trace_id, "capability": capability},
                 what="a read", timeout=timeout)


def post_perform(plugin: str, tool: str, args: dict, *, trace_id: str, span_id: str, ns: str, cwd: str, tap: dict, capability: str,
                 timeout: float = 330.0) -> dict:
    """Ask the agent to run ONE parked call on the owner's tap, and WAIT: `{"data": {...}}` or `{"says":
    "..."}`.

    As `post_read`, with `tap` the owner's signed decision (`core.tools.tapped.Tap.to_wire`) and `capability`
    the sentinel's perform capability for this one call. An empty capability is refused before sending: the
    agent holds no standing token, and the console's own would be the wrong one to lend."""
    if not capability:
        raise CellRefused("a parked call is run under the capability its tap minted, and none was given")
    return _wait("/perform", {"plugin": plugin, "tool": tool, "args": args, "trace_id": trace_id, "span_id": span_id, "ns": ns,
                              "cwd": cwd, "tap": tap, "capability": capability}, what="a parked call", timeout=timeout)


def post_script(job: str, *, sha256: str, trace_id: str, capability: str, timeout: float) -> dict:
    """Ask the agent to run a script task's script once in the runner, and WAIT: `{"exit", "output", "says"}`. Only the name and the
    digest the console checked are on this wire: the agent reads the script from its own copy of the store and refuses another."""
    return _wait("/script", {"job": job, "sha256": sha256, "trace_id": trace_id, "capability": capability},
                 what="a script", timeout=timeout)


async def _events(lines):
    """Turn SSE lines into `(event, payload)` pairs.

    A function so it can be tested without a network call. As tolerant as hostd's reader: the space after the
    colon is optional, a blank line resets the event, and a malformed frame is skipped.
    """
    event = "message"
    async for line in lines:
        line = line.strip()
        if not line:
            event = "message"
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            try:
                yield event, json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue

def post_resume(trace_id: str, *, capability: str, here: bool = False,
                timeout: float = 30.0) -> dict:
    """Ask the room to continue a run that stopped. Answers `{trace_id, accepted}`.
    `capability` IS REQUIRED — this leg's own re-mint, see `post_turn`."""
    body = json.dumps({"trace_id": trace_id, "here": here, "capability": capability}).encode()
    call = urllib.request.Request(
        f"{base_url()}/resume", data=body, method="POST",
        headers={"Authorization": f"Bearer {_token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            return json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")[:400]
        restarting = _restarting(exc.code, raw)
        if restarting is not None:
            raise restarting from None
        raise CellRefused(f"the room answered {exc.code} to a resume: {raw}",
                          status=exc.code, detail=raw) from None
    except urllib.error.URLError as exc:
        raise CellUnavailable(
            f"the room is not answering at {base_url()} ({exc.reason})") from None
    except http.client.IncompleteRead as exc:
        # A status line arrived and the body broke off: the agent may have taken the turn, so `CellRefused`
        # (may be running), not `CellUnavailable`.
        raise CellRefused(
            f"the agent answered, but its body broke off mid-read ({exc})") from None
    except http.client.HTTPException as exc:
        # `urlopen` wraps only `OSError`; a raw `BadStatusLine` means no valid answer: the turn was never
        # taken.
        raise CellUnavailable(
            f"the agent is not answering at {base_url()} ({exc})") from None


async def stream_turn(trace_id: str, *, timeout: float = 3600.0):
    """Yield `(event, payload)` for a turn as the room publishes them.

    httpx, not urllib: a blocking read would hold the door's loop for a whole generation.
    """

    headers = {"Authorization": f"Bearer {_token()}"}
    url = f"{base_url()}/turn/{trace_id}/stream"
    try:
        async with httpx.AsyncClient(timeout=timeout, mounts=hops.httpx_mounts()) as client:
            async with client.stream("GET", url, headers=headers) as answer:
                if answer.status_code >= 400:
                    body = (await answer.aread()).decode(errors="replace")[:400]
                    raise CellRefused(f"the room answered {answer.status_code}: {body}",
                                      status=answer.status_code, detail=body)
                async for frame in _events(answer.aiter_lines()):
                    yield frame
    except httpx.HTTPError as exc:
        raise CellUnavailable(f"the room's stream ended: {exc}") from None


async def holds(trace_id: str, *, timeout: float = 10.0) -> bool:
    """Is the room running this trace right now? Reads only the first frame after `accepted`: a held run
    answers with its ring (and a `live` marker); an unknown or lost run answers one stored `done`
    (`from_store`). A room that cannot be reached or refuses holds nothing to follow."""
    try:
        stream = stream_turn(trace_id, timeout=timeout)
        try:
            async for event, payload in stream:
                if event == "accepted":
                    continue
                return not (event == "done" and isinstance(payload, dict) and payload.get("from_store"))
        finally:
            await stream.aclose()
    except (CellUnavailable, CellRefused):
        return False
    return False
