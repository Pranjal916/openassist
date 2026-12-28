"""`execute()`: the gateway deciding and performing a call in one round trip.

Reached through `gateway_client`, which re-exports `Run`/`execute`; import it from there. It uses
`gateway_client`'s private pieces (`_bearer`, `_post`, `_request_body`, `_decision_from_payload`)
through a local import in each function, since `gateway_client` imports this module at its bottom.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from core.security import sentinel_wire as wire

if TYPE_CHECKING:
    from core.security.gateway_client import Decision

__all__ = ["Run", "execute", "SOURCE_CONTENT_TYPE"]

#: A `fetch_source` download's reply, as frames (`gateway/internal/outbound/frames.go`): a head (the `Response` before its body), data as it
#: arrives, a tail (`SourceTail`). One kind byte, a four-byte big-endian length, the payload; each kind's payload bounded as the gateway bounds it.
SOURCE_CONTENT_TYPE = "application/x-openassist-source"
_FRAME_MAX = {b"H": 64 << 10, b"T": 64 << 10, b"D": 1 << 20}


@dataclass(frozen=True)
class Run:
    """What `/execute` did: the decision, and only past an allow what the command did.

    Read `ran` first: a refusal, a repeat and an undispatched call all come back with empty output.
    """

    decision: Decision
    ran: bool
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    dropped: int = 0
    timed_out: bool = False
    #: Explains an allow that did not run, or names what a call that DID run left behind
    #: (a background process that outlived it).
    note: str = ""
    #: Why an allowed call did not run (`already_ran`, `in_flight`, `outcome_unknown`, `dispatch_failed`,
    #: `not_performed_here`); empty whenever `ran` is true. See `NotRun` in `gateway/api/v1/request.go`:
    #: the decision stays `allow` and the status 200, so this is the only signal.
    not_run: str = ""
    #: What a fetch came back with, apart from `stdout` so a body is never read as a command's output.
    status: int = 0
    content_type: str = ""
    #: Where the bytes came from, which is not the url that was asked for when a redirect
    #: was followed. Every hop was decided against the same rules as the first.
    final_url: str = ""
    body: str = ""
    #: How a performed SEARCH was answered — `ok`, `anomaly`, `refused` or `empty`, the value
    #: the gateway's own counter recorded (`Response.Outcome`). Empty for every other answer.
    outcome: str = ""
    #: The wire contract this answer is written to, same meaning as `Decision.version`.
    version: int = 0
    #: A streamed download's whole length and the most this machine keeps (the tail's `total` and `cap`), so a refusal says both numbers.
    total: int = 0
    cap: int = 0
    #: Why a streamed download that began did not finish ("" when it did); its bytes were handed on and are not the whole.
    failed: str = ""


def _run_from_payload(payload: dict) -> Run:
    """Everything `/execute` answers, decoded once through `authorize()`'s `_decision_from_payload`. An unreadable one is a
    denial that ran nothing, never a raise."""
    from core.security import gateway_client

    try:
        return _decoded_run(payload, gateway_client)
    except (AttributeError, TypeError, ValueError) as exc:
        return Run(gateway_client.Decision("deny", gateway_client.G0_BAD_DECISION,
                                           f"unreadable answer ({type(exc).__name__})"), ran=False)


#: The `Response` keys a `Run` reads beside its `Decision`, which is decoded on its own and
#: never raises: a garbled decision field denies without unreading what the command did.
_RUN_KEYS = ("ran", "exit_code", "stdout", "stderr", "output_dropped", "timed_out", "note",
             "not_run", "status", "content_type", "final_url", "body", "outcome", "version")


def _decoded_run(payload: dict, gateway_client) -> Run:
    answer = wire.decode(wire.Response, payload, keys=_RUN_KEYS)
    return Run(
        decision=gateway_client._decision_from_payload(payload),
        ran=answer.ran, exit_code=answer.exit_code, stdout=answer.stdout, stderr=answer.stderr,
        dropped=answer.output_dropped, timed_out=answer.timed_out, note=answer.note,
        not_run=answer.not_run, status=answer.status, content_type=answer.content_type,
        final_url=answer.final_url, body=answer.body, outcome=answer.outcome,
        version=answer.version,
    )


def execute(
    *,
    trace_id: str,
    span_id: str,
    ns: str,
    tool: str,
    tool_input: dict,
    session_id: str = "",
    cwd: str = "",
    declared_tools: Sequence[str] | None = None,
    approval_id: str = "",
    approved_tool: str = "",
    approved_digest: str = "",
    approved_sha256: str = "",
    approval_mac: str = "",
    approval_decided_at: str = "",
    approval_scope: str = "",
    unattended: bool = False,
    influenced_by: Sequence[str] | None = None,
    #: `None` resolves to `gateway_client.EXECUTE_CEILING_S` in the body: a default value is evaluated eagerly.
    timeout_s: float | None = None,
    parent_trace_id: str = "",
    parent_span_id: str = "",
    depth: int = 0,
    sink: Callable[[Run, bytes], None] | None = None,
) -> Run:
    """Ask the gateway to decide this call and, if it may, run it.

    One round trip: no execution token comes back, since a door reachable with a token is reachable
    by whoever holds one. Fails closed like `authorize`: unreachable is a denial that did not run.

    `approval_id`/`approved_tool`/`approved_digest`/`approved_sha256` spend a tap for a resumed call;
    the gateway recomputes the fingerprint, so a different call falls through to a fresh `need_approval`.
    `timeout_s` is how long this caller will wait; the gateway clamps it to `[1s, EXECUTE_CEILING_S]`
    (`Request.Budget`), and `None` asks for the ceiling. The read deadline adds `_EXECUTE_SOCKET_GRACE_S`
    so it never races the gateway's answer. `parent_trace_id`/`parent_span_id`/`depth` as for
    `authorize` (a task's web calls need them to find the spawn's grant). `sink` takes a streamed
    download (`fetch_source`): the head's `Run` and each body piece; the returned `Run` has no body.
    """
    from core.security import gateway_client

    if timeout_s is None:
        timeout_s = gateway_client.EXECUTE_CEILING_S
    if not (bearer := gateway_client._bearer()):
        return Run(gateway_client.Decision("deny", gateway_client.G0_NO_BEARER,
                                           gateway_client._NO_BEARER_REASON), ran=False)
    body = gateway_client._request_body(
        trace_id=trace_id, span_id=span_id, ns=ns, tool=tool, tool_input=tool_input,
        session_id=session_id, cwd=cwd, declared_tools=declared_tools,
        approval_id=approval_id, approved_tool=approved_tool,
        approved_digest=approved_digest, approved_sha256=approved_sha256,
        approval_mac=approval_mac, approval_decided_at=approval_decided_at,
        approval_scope=approval_scope,
        unattended=unattended, influenced_by=influenced_by, timeout_s=timeout_s,
        parent_trace_id=parent_trace_id, parent_span_id=parent_span_id, depth=depth,
    )
    if sink is not None:
        return _streamed(body, timeout_s + gateway_client._EXECUTE_SOCKET_GRACE_S, bearer, sink, gateway_client)
    try:
        payload = gateway_client._post(
            "/execute", body, timeout_s + gateway_client._EXECUTE_SOCKET_GRACE_S, bearer=bearer)
    except gateway_client._GatewayError as exc:
        return Run(gateway_client.Decision("deny", exc.rule, exc.reason), ran=False)
    return _run_from_payload(payload)


def _frame(stream) -> tuple[bytes, bytes]:
    head = stream.read(5)
    if len(head) < 5:
        raise ValueError("the reply ended before the gateway said the download was over")
    kind, size = head[:1], struct.unpack(">I", head[1:])[0]
    if kind not in _FRAME_MAX or size > _FRAME_MAX[kind]:
        raise ValueError(f"the reply carried a frame it may not ({kind!r}, {size} bytes)")
    payload = stream.read(size)
    if len(payload) < size:
        raise ValueError("the reply ended inside a frame")
    return kind, payload


def _streamed(body: dict, timeout_s: float, bearer: str, sink: Callable[[Run, bytes], None], gateway_client) -> Run:
    """`/execute` for a call whose answer may stream (`fetch_source`): a JSON answer is decoded as ever; a framed one hands `sink` the
    head's `Run` with each data frame as it arrives (an empty one first, so a sink sees the head before any byte), and the tail completes the
    `Run`. Nothing is held whole here. A broken stream is a `Run` that ran with `failed` said."""
    try:
        response = gateway_client._opened("/execute", body, timeout_s, bearer=bearer)
    except gateway_client._GatewayError as failed:
        return Run(gateway_client.Decision("deny", failed.rule, failed.reason), ran=False)
    with response:
        if response.headers.get("Content-Type") != SOURCE_CONTENT_TYPE:
            try:
                payload = json.loads(response.read() or b"")
            except (ValueError, OSError) as exc:
                failed = gateway_client._unreachable(exc)
                return Run(gateway_client.Decision("deny", failed.rule, failed.reason), ran=False)
            return _run_from_payload(payload if isinstance(payload, dict) else {})
        run = Run(gateway_client.Decision("allow", "", ""), ran=True)
        try:
            kind, raw = _frame(response)
            if kind != b"H":
                raise ValueError("the reply did not open with its head")
            run = _run_from_payload(json.loads(raw))
            sink(run, b"")
            while (frame := _frame(response))[0] == b"D":
                sink(run, frame[1])
            tail = json.loads(frame[1])
        except (ValueError, OSError) as exc:
            return replace(run, failed=str(exc))
    return replace(run, dropped=int(tail.get("dropped") or 0), timed_out=bool(tail.get("timed_out")), total=int(tail.get("total") or 0),
                   cap=int(tail.get("cap") or 0), failed=str(tail.get("error") or ""))
