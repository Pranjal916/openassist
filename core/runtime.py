"""What kind of process this is: which machine it runs on, and which service it is.

One predicate for three services: `core.api`, `hostd.server` and the Go gateway refuse a non-loopback
bind except in a container, where a wildcard is scoped by the network namespace. The Go twin is
`gateway/cmd/gateway/main.go:inContainer`, pinned by `tests/api/test_bind_and_suite_boundaries.py`.
Machine markers are read live; the service role is claimed, not read (`mark_service()`).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

from core.types import now_ms

__all__ = ["in_container", "on_machine_hosts", "DEFAULT_ON_MACHINE_HOSTS",
           "LOOPBACK_SPELLINGS", "instance", "INSTANCE_ENV",
           "ON_MACHINE_HOSTS_ENV", "mark_service", "service_role", "process_started_ms",
           "ROLE_ENV", "FIRST_TOKEN_ENV", "DEFAULT_FIRST_TOKEN_S", "first_token_s", "STREAM_IDLE_ENV", "DEFAULT_STREAM_IDLE_S", "stream_idle_s",
           "CHAIN_POOL_ENV", "CHAIN_FIRST_ENV", "CHAIN_FLOOR_ENV",
           "DEFAULT_CHAIN_POOL_S", "DEFAULT_CHAIN_FIRST_S", "DEFAULT_CHAIN_FLOOR_S",
           "chain_pool_s", "chain_first_s", "chain_floor_s",
           "DEFAULT_WAIT_ENV", "MAX_WAIT_ENV", "DEFAULT_WAIT_S", "MAX_WAIT_S",
           "default_wait_s", "max_wait_s", "set_scheduler_child", "mark_scheduler_child",
           "kick_scheduler_child"]

#: The file docker writes into every container it builds. Present in the images
#: `deploy/openassist.Dockerfile` and `deploy/gateway.Dockerfile` produce.
DOCKERENV = Path("/.dockerenv")
#: What podman (and containerd-based runtimes that follow it) write instead.
CONTAINERENV = Path("/run/.containerenv")


def in_container() -> bool:
    """True when this process is inside a container.

    It changes a bind decision: on a host `0.0.0.0` exposes every interface, in a container one
    namespace the compose file already decided. Markers: `/.dockerenv`, podman's `/run/.containerenv`,
    and `OPENASSIST_IN_CONTAINER`, read as exactly `1` (the empty string is how tests spell unset).
    """
    try:
        if DOCKERENV.exists() or CONTAINERENV.exists():
            return True
    except OSError:
        # A stat that cannot be taken is not evidence of a container. Fall through to the
        # variable rather than failing a bind the operator asked for.
        pass
    return os.environ.get("OPENASSIST_IN_CONTAINER") == "1"


#: The addresses that reach this process: same kernel, memory and page cache (`core/inference/window`
#: asks whether the RAM it measures is the model's). `host.docker.internal` is not here but is in the
#: set below: from a container it is this machine, but not this memory space.
LOOPBACK_SPELLINGS = ("localhost", "127.0.0.1", "::1", "[::1]")

#: The default answer to "is this address this machine?", derived from the set above plus
#: `host.docker.internal` (a container reaching the host's Ollama still reaches this machine).
DEFAULT_ON_MACHINE_HOSTS = (*LOOPBACK_SPELLINGS, "host.docker.internal")

#: What a deployment sets to change it. Comma-separated, and the whole set is replaced
#: rather than added to: "which addresses count as this machine" is a claim, and a variable
#: that could only widen it would be a variable that can only weaken the gate.
ON_MACHINE_HOSTS_ENV = "OPENASSIST_ON_MACHINE_HOSTS"


def on_machine_hosts() -> frozenset[str]:
    """Which hostnames mean "this machine": one definition, read by everything that asks.

    A function, read per call. Inside a container `host.docker.internal` means off this container, which
    is not what the admission gate means (it would admit an off-room endpoint free and uncarded):
    `tests/security/test_admission.py` and `tests/deploy/test_compose.py` guard it. Not `core/api/door.py`'s
    `LOOPBACK_HOSTS` (which interfaces may be bound): folding them would let a model host widen a bind guard.
    """
    raw = os.environ.get(ON_MACHINE_HOSTS_ENV, "")
    if not raw.strip():
        return frozenset(DEFAULT_ON_MACHINE_HOSTS)
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


#: Which service this process is: `console`, `agent` or `vault`. Unset on a host, and
#: unclaimed by anything that is not the service itself.
ROLE_ENV = "OPENASSIST_ROLE"

#: The run whose `bash` tool started this process (`core.agent.toolbox._bash`), so a run reaching the CLI
#: is not a tap (`openassist schedule run`). A marker, not a wall: the shell can unset it.
RUN_SHELL_ENV = "OPENASSIST_RUN_TRACE"

#: Which stack this process belongs to, a name the deployment chooses (empty by default). Not the role
#: (what a process does): a port is not an identity, and the journey must know it is talking to its own
#: door before it enrols keys or destroys volumes.
INSTANCE_ENV = "OPENASSIST_INSTANCE"

_role: str | None = None
_started_ms: int = now_ms()


def mark_service() -> str | None:
    """Claim this process's role and stamp its start. Once, by a service, at boot.

    Claimed, not inherited: a `docker compose exec` gets the service's environment, and must not stamp rows as the service.
    """
    global _role, _started_ms
    _role = (os.environ.get(ROLE_ENV) or "").strip().lower() or None
    _started_ms = now_ms()
    return _role


def service_role() -> str | None:
    """The role this process claimed, or None if it never claimed one."""
    return _role


#: The scheduler child this process spawned (`core.cli.childprocs`), if any; here because `core.jobs.scheduler`
#: may not import `core.cli`. The `Popen` object, never a bare pid: a pid can be reused by a stranger.
_scheduler_child: Any = None


def set_scheduler_child(proc: Any) -> None:
    """Record (or clear, on exit) the scheduler child this process owns — a
    `subprocess.Popen`, kept opaque here so this module need not import `subprocess`
    for the one attribute (`.pid`) it would otherwise want."""
    global _scheduler_child
    _scheduler_child = proc


def mark_scheduler_child(key: str, proc: Any) -> None:
    """`set_scheduler_child`, but a no-op for any child key but `"scheduler"` — so
    `core.cli.childprocs` can call it at every one of a child's lifecycle points without
    naming which child it is at each call site."""
    if key == "scheduler":
        set_scheduler_child(proc)


def kick_scheduler_child() -> bool:
    """Signal the scheduler child to wake now, if this process still owns a live one; False when there is nothing to signal.

    Refuses anything but a real `Popen`, before `poll()`: a leftover test fake must never reach `send_signal`.
    """
    import signal
    import subprocess

    global _scheduler_child
    proc = _scheduler_child
    if proc is None:
        return False
    if not isinstance(proc, subprocess.Popen):
        return False
    if proc.poll() is not None:
        _scheduler_child = None
        return False
    try:
        proc.send_signal(signal.SIGUSR1)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def instance() -> str:
    """The name this deployment gave itself, or "" — read per call, never cached.

    Read per call rather than claimed at boot like `mark_service`, because unlike a role
    it is a fact about the DEPLOYMENT rather than about this process: every process in a
    stack answers the same thing, `exec` included, and there is nothing for a short-lived
    command to steal by inheriting it.
    """
    return (os.environ.get(INSTANCE_ENV) or "").strip()


def process_started_ms() -> int:
    """When this process started, near enough: import time, or the `mark_service()` call."""
    return _started_ms


#: How long a model may stay silent before the chain moves on. Bounds only "has this member
#: said anything yet": after its first word the run's wall clock governs. The journey sets 5.
FIRST_TOKEN_ENV = "OPENASSIST_FIRST_TOKEN_S"
DEFAULT_FIRST_TOKEN_S = 60.0


def _env_seconds(name: str, default: float) -> float:
    """A positive number of seconds from an env var, or `default` when it is unset, does
    not parse, is not positive, or is not finite. Shared so the deadlines and waits below
    cannot drift into disagreeing about what an empty or bad value means."""
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return value if (math.isfinite(value) and value > 0) else default


#: THE IDLE WATCHDOG BETWEEN STREAM CHUNKS (pattern from Hermes Agent, MIT, `agent/chat_completion_stream_monitor.py`): once a stream has said a
#: word, a read that hears nothing for this long ends the call as a stall, instead of waiting out the run's whole wall clock.
STREAM_IDLE_ENV = "OPENASSIST_STREAM_IDLE_S"
DEFAULT_STREAM_IDLE_S = 180.0


def stream_idle_s() -> float:
    """Seconds a stream that has begun may go silent, from `OPENASSIST_STREAM_IDLE_S` or 180."""
    return _env_seconds(STREAM_IDLE_ENV, DEFAULT_STREAM_IDLE_S)


def first_token_s() -> float:
    """The first-token deadline in seconds, from `OPENASSIST_FIRST_TOKEN_S` or 60. A value
    that does not parse, is not positive, or is not finite is the default rather than no
    deadline."""
    return _env_seconds(FIRST_TOKEN_ENV, DEFAULT_FIRST_TOKEN_S)


#: THE CHAIN'S SHARED TIME BUDGET (a design decision). One `ChainClient.chat`
#: call — one model request inside a turn, not the whole turn — spends this pool across
#: every member it tries, so an N-member chain's total fallthrough time is bounded whatever
#: N is: without it, each member paid its own `first_token_s` in full and a long chain could
#: run the turn's whole wall clock before the loop ever saw a `budget_exceeded`.
#:
#: On a fallback chain every member's first-token deadline (`core.inference.attempt.deadline`)
#: is capped at `OPENASSIST_CHAIN_ATTEMPT_S` (a third of the pool unless set); the first
#: member attempted is also capped at `CHAIN_FIRST_S`, and none gets more than `pool_left`. The first member asked
#: with nobody behind it (a chain of one, or the rest cooling or refused) is not capped at that share: the cap is for a
#: fall-through, and a resident local model's first answer in a new chat can take longer than a third of the pool.
#: Below `CHAIN_FLOOR_S` the chain stops trying members rather than asking one at a deadline
#: not worth having.
#:
#: THE ONE EXCEPTION IS A COLD ON-MACHINE HEAD (`core/inference/cold.py`): it is asked with
#: `LOAD_FIRST_TOKEN_S` below, which can exceed the pool, and the pool is charged only the
#: ordinary share of that wait. So a call's wall time is at most the load deadline plus the
#: pool, and the turn's `max_wall_clock_s` still bounds the whole. Charging the load in full
#: would end the chain at the floor after a head that failed to load, and cap it at the pool
#: would fail over to a free provider on every cold start, which is what this exists to stop.
CHAIN_POOL_ENV = "OPENASSIST_CHAIN_POOL_S"
CHAIN_FIRST_ENV = "OPENASSIST_CHAIN_FIRST_S"
CHAIN_FLOOR_ENV = "OPENASSIST_CHAIN_FLOOR_S"
DEFAULT_CHAIN_POOL_S = 90.0
DEFAULT_CHAIN_FIRST_S = 60.0
DEFAULT_CHAIN_FLOOR_S = 15.0


def chain_pool_s() -> float:
    """The chain's whole time-to-first-token pool for one model call, seconds."""
    return _env_seconds(CHAIN_POOL_ENV, DEFAULT_CHAIN_POOL_S)


def chain_first_s() -> float:
    """The deadline the FIRST member tried gets, capped by whatever is left of the pool."""
    return _env_seconds(CHAIN_FIRST_ENV, DEFAULT_CHAIN_FIRST_S)


def chain_floor_s() -> float:
    """Below this much pool left, the chain stops trying members rather than asking one at
    a deadline not worth having."""
    return _env_seconds(CHAIN_FLOOR_ENV, DEFAULT_CHAIN_FLOOR_S)


#: A RATE LIMIT IS WAITED OUT ONCE, BY THE CHAIN (`core/inference/chain.ChainClient`). A member
#: that answers 429 when the wire did not ask again on the provider's own word — no hint at
#: all, or a hint past the wire's 20 s — is asked once more after `min(hint or
#: DEFAULT_WAIT_S, MAX_WAIT_S, what is left of the turn's 60 s wait budget)`. A second 429
#: falls through the chain, or ends a picked model's turn in a line naming the wait. The wait
#: is the turn's (it spends the same budget the wire's own waits do) and never the pool's.
#: THE DEFAULT EXISTS BECAUSE A ROUTER CAN REFUSE WITHOUT SAYING WHEN: the free router's 429
#: body is "All models exhausted … wait for rate limits to reset", with no `Retry-After` and
#: no `retryAtMs`, so without a default there is no number to wait. The journey sets 2 and 3.
DEFAULT_WAIT_ENV = "OPENASSIST_DEFAULT_WAIT_S"
MAX_WAIT_ENV = "OPENASSIST_MAX_WAIT_S"
DEFAULT_WAIT_S = 30.0
MAX_WAIT_S = 60.0


def default_wait_s() -> float:
    """How long the chain waits on a 429 that named no wait of its own, seconds."""
    return _env_seconds(DEFAULT_WAIT_ENV, DEFAULT_WAIT_S)


def max_wait_s() -> float:
    """The longest single wait the chain takes on a 429, whatever the provider asked for."""
    return _env_seconds(MAX_WAIT_ENV, MAX_WAIT_S)


#: A LOCAL MODEL'S FIRST ANSWER AFTER IT WAS UNLOADED IS A LOAD, NOT A HANG (`core/inference/cold.py`).
#: A picked on-machine model not heard from in the last `WARM_FOR_S` is asked with the
#: first-token deadline `LOAD_FIRST_TOKEN_S` instead of the ordinary one, and the stream says it
#: is loading. `WARM_FOR_S` matches Ollama's own default keep-alive (5 min).
LOAD_FIRST_TOKEN_ENV = "OPENASSIST_LOAD_FIRST_TOKEN_S"
WARM_FOR_ENV = "OPENASSIST_WARM_FOR_S"
DEFAULT_LOAD_FIRST_TOKEN_S = 300.0
DEFAULT_WARM_FOR_S = 300.0


def load_first_token_s() -> float:
    """The first-token deadline a cold local pick is asked with, seconds."""
    return _env_seconds(LOAD_FIRST_TOKEN_ENV, DEFAULT_LOAD_FIRST_TOKEN_S)


def warm_for_s() -> float:
    """How long after its last answer a local model is taken to still be resident."""
    return _env_seconds(WARM_FOR_ENV, DEFAULT_WARM_FOR_S)


#: How long the critic waits for a loading local pick to become resident before it gives up
#: and says so (an `unreviewed` verdict plus a finding), rather than share the GPU with it.
CRITIC_LOAD_WAIT_ENV = "OPENASSIST_CRITIC_LOAD_WAIT_S"
DEFAULT_CRITIC_LOAD_WAIT_S = 10.0


def critic_load_wait_s() -> float:
    """The longest the critic waits on a model that is loading, seconds."""
    return _env_seconds(CRITIC_LOAD_WAIT_ENV, DEFAULT_CRITIC_LOAD_WAIT_S)


#: How many characters of each tool output a turn that could not compose its answer keeps
#: in its closing line, per step.
KEPT_OUTPUT_ENV = "OPENASSIST_KEPT_OUTPUT_CHARS"
DEFAULT_KEPT_OUTPUT_CHARS = 1200


def kept_output_chars() -> int:
    """Per-step cap on the tool output kept when the chain gave out after tool work."""
    return int(_env_seconds(KEPT_OUTPUT_ENV, float(DEFAULT_KEPT_OUTPUT_CHARS)))
