"""Whether what a run reaches is answering yet: the sentinel (mints capabilities), hostd (puts the
model's key on the call) and the agent (runs tasks). `/health` also reads the runner, the rooms broker and the channels service.

The console comes up before the agent, so the clock's first pass could fire with nothing to run on. The
daemon holds its first pass on `waiting_on` (`Daemon.ready`, wired in `core.cli.owner`); `/health` reads
`boundary`: the same probes at a shorter patience, together.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as ProbeTimeout

from core.clients import cell as cell_client
from core.clients import hostd as hostd_client
from core.security import gateway_client

__all__ = ["boundary", "waiting_on", "agent_answers", "NEEDED", "PROBE_THREAD_PREFIX"]

#: Where the rooms broker is (`core.sandbox.rooms.URL_ENV`, which a test holds equal). Unset on a deployment with no rooms.
_ROOMS_ENV = "OPENASSIST_ROOMS_URL"
#: Where the channels service is (`core.channels.adapters.client.URL_ENV`, held equal by a test). Unset on a deployment with none.
_CHANNELS_ENV = "OPENASSIST_CHANNELS_URL"

#: The two the console cannot work without, and the only ones `/health`'s `ready` follows: the agent starts
#: after the console's check passes, so that check must not wait for the agent. `status` follows all.
NEEDED = ("sentinel", "vault")

#: One probe's patience. A service that takes longer than this to say "ok" is not ready for a run either.
_PROBE_TIMEOUT_S = 2.0

#: `/health`'s patience per probe: the container check gives the route four seconds and the probes run
#: together, so this plus `_PROBE_SLACK_S` must stay under it. Not lower: a local model streaming on the
#: same box slows a hop past one second. The page also wants two misses in a row
#: (`frontend/src/kernel/lib/services.ts`).
HEALTH_PROBE_TIMEOUT_S = 2.0

#: What `boundary` waits beyond a probe's patience before counting it as not answering: `_answer` bounds
#: each socket operation, not the whole answer, so a probe could otherwise hold the route for good.
_PROBE_SLACK_S = 0.5

#: The pool threads' name prefix. They are the process's, so the test suite's thread guard
#: (`tests.doubles.join_threads_started_since`) does not count them as a test's.
PROBE_THREAD_PREFIX = "health-probe"

#: One pool for every `/health` call, not one per call, started lazily. Eight workers for at most four
#: services, so a probe that never returns cannot starve the others.
_PROBES = ThreadPoolExecutor(max_workers=8, thread_name_prefix=PROBE_THREAD_PREFIX)

#: The probe of each service running now: the next call joins a hung probe rather than taking another
#: worker, so the pool is never more than one worker per service short.
_IN_FLIGHT: dict[str, Future] = {}
_IN_FLIGHT_LOCK = threading.Lock()


def _probe(name: str, ask) -> Future:
    """The probe of `name` that is running, or a new one on `_PROBES`. Calls that arrive together share an answer, and a probe that has not returned is asked for again by no one."""
    with _IN_FLIGHT_LOCK:
        running = _IN_FLIGHT.get(name)
        if running is None or running.done():
            running = _IN_FLIGHT[name] = _PROBES.submit(ask)
        return running


def _answer(url: str, headers: dict[str, str] | None = None, timeout: float = _PROBE_TIMEOUT_S) -> dict | None:
    """What `url` answered, or None when it did not (down, refused, slow, not JSON)."""
    try:
        with gateway_client.NO_PROXY_OPENER.open(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as reply:
            body = json.loads(reply.read().decode() or "{}")
    except Exception:                                                     # noqa: BLE001
        return None
    return body if isinstance(body, dict) else None


def _sentinel_answers(timeout: float) -> bool:
    """The sentinel answers the holder of the standing bearer with its policy hash and anyone else with liveness only (`handleHealthz`), so the hash is what
    says the bearer was taken, and a sentinel that will not mint this process a capability is not one it can use."""
    sentinel = _answer(f"{gateway_client.gateway_url()}/healthz", gateway_client.bearer_headers(), timeout)
    return bool(sentinel and sentinel.get("policy_sha256"))


def _vault_answers(timeout: float) -> bool:
    """hostd, the key holder, which runs as the `vault` service."""
    return _answer(f"{hostd_client.base_url()}/healthz", timeout=timeout) is not None


def agent_answers(timeout: float = HEALTH_PROBE_TIMEOUT_S) -> bool:
    """Whether the agent takes a request now; True too for a deployment that has none (the host lane runs a turn in the console)."""
    return not cell_client.configured() or _answer(f"{cell_client.base_url()}/healthz", timeout=timeout) is not None


def _rooms_answer(timeout: float) -> bool:
    """The rooms broker answers and its container engine does: a broker with no engine starts no plugin."""
    reply = _answer(f"{os.environ.get(_ROOMS_ENV, '').rstrip('/')}/healthz", timeout=timeout)
    return bool(reply and reply.get("ok") is True and reply.get("engine") is not False)


def _answered_within(future, timeout: float):
    """What the probe answered, or None when it has not by its patience and the slack: the same as a service that is silent."""
    try:
        return future.result(timeout=timeout + _PROBE_SLACK_S)
    except ProbeTimeout:
        return None


def boundary(timeout: float = HEALTH_PROBE_TIMEOUT_S) -> dict[str, bool]:
    """Whether what the console works with answers it now, for `/health`: the sentinel and the vault always,
    and where deployed the agent, the runner, the rooms broker and the channels service, probed together. The runner's socket is
    on the agent's side, so the agent reports it in its `/healthz`; with the agent silent the runner is
    listed as not reachable, not left out."""
    asked: dict = {"sentinel": lambda: _sentinel_answers(timeout), "vault": lambda: _vault_answers(timeout)}
    if cell_client.configured():
        asked["agent"] = lambda: _answer(f"{cell_client.base_url()}/healthz", timeout=timeout)
    if os.environ.get(_ROOMS_ENV, "").strip():
        asked["rooms"] = lambda: _rooms_answer(timeout)
    if channels := os.environ.get(_CHANNELS_ENV, "").strip():
        asked["channels"] = lambda: _answer(f"{channels.rstrip('/')}/healthz", timeout=timeout)
    found = {name: _probe(name, ask) for name, ask in asked.items()}
    answers = {name: _answered_within(future, timeout) for name, future in found.items()}
    reachable = {name: bool(answers[name]) for name in ("sentinel", "vault")}
    if "agent" in answers:
        agent = answers["agent"]
        reachable["agent"] = agent is not None
        if agent is None:
            reachable["runner"] = False
        elif isinstance(agent.get("runner"), bool):
            reachable["runner"] = agent["runner"]
    reachable.update({name: bool(answers[name]) for name in ("rooms", "channels") if name in answers})
    return reachable


def waiting_on() -> str | None:
    """The first of the sentinel, the key holder and the agent that does not answer yet, in words, or None when all do."""
    if not _sentinel_answers(_PROBE_TIMEOUT_S):
        return "the sentinel"
    if not _vault_answers(_PROBE_TIMEOUT_S):
        return "the key holder"
    if cell_client.configured() and _answer(f"{cell_client.base_url()}/healthz") is None:
        return "the agent"
    return None
