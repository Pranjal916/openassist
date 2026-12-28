"""What a run is asked for and what it comes back with; here so `hold.py` avoids an import cycle (`run.py` re-exports all seven)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields

from core.types import Caps, Event

__all__ = ["Cancelled", "RunRequest", "RunOutcome", "PlanHook", "EventHook", "WaitHook"]


class Cancelled(Exception):
    """Raised by an `on_plan` callback that wants the run abandoned before it spends."""


@dataclass(frozen=True)
class RunRequest:
    text: str
    ns: str | None = None
    tier: str | None = None
    caps: Caps = field(default_factory=Caps)
    memory: bool = True
    memory_k: int = 8
    dry_run: bool = False
    verbose: bool = False
    # False pins the run here: `local_only`, and admission refuses off-box endpoints.
    allow_cloud: bool = True
    provider: tuple[str, str] | None = None
    trace_id: str | None = None
    job: str | None = None
    interactive: bool = False
    # True when nobody can be asked: a pause becomes a refusal the run steps over. Explicit, since `job`,
    # `interactive` and `source` disagree; False is attended.
    unattended: bool = False
    spoken: bool = False
    mode: str = "act"
    plan_approved: bool = False
    tools: str | None = None

    history: tuple[dict, ...] = ()         # local: the conversation so far
    #: The session `history` came from, so the run re-reads it at start (a queued follow-up must see the answer
    #: before it). `None` keeps the snapshot.
    history_of: str | None = None
    #: The stored question this run answers, left out of the re-read by id, never by position.
    asked_id: int | None = None
    # The conversation (session id), or None for a one-shot; keys the pinned block and provider sync.
    workdir_key: str | None = None
    # Where this turn came from, for the run row. api | chat | openai | cli | job | subagent.
    source: str = "cli"
    #: The role the run's chain comes from, `chat` when None; a background task names its own.
    role: str | None = None
    #: Seconds this run's chain may wait out rate limits; None is the turn's minute, tasks get longer.
    wait_budget_s: float | None = None
    #: What the console adds beside the question (a remember line, a preamble, the Today block), handed over
    #: after the question as a call's result, so the owner's message holds only the owner's words.
    framing: str = ""
    #: The question's stored origin with the sentinel's receipt; None when nothing vouched. Never rendered into a prompt.
    origin: dict | None = None
    #: The console-vouched space the run answers in (`spacepin`): with `space_is_pinned`, memory reads use
    #: `pinned_space` for the run's life.
    pinned_space: str | None = None
    space_is_pinned: bool = False

    # A turn crosses processes as JSON, so tuples and `Caps` are restored explicitly.

    def to_dict(self) -> dict:
        """This request flattened; `from_dict` restores the types `asdict` loses."""
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "RunRequest":
        """Rebuild one with every field's type restored; unknown keys are refused as version skew, not dropped."""
        known = {f.name for f in fields(cls)}
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"unknown request fields: {sorted(unknown)}")

        data = dict(raw)
        if isinstance(data.get("caps"), dict):
            data["caps"] = Caps(**data["caps"])
        if data.get("provider") is not None:
            slug, model = data["provider"]
            data["provider"] = (str(slug), str(model))
        if data.get("history") is not None:
            data["history"] = tuple(dict(turn) for turn in data["history"])
        return cls(**data)


@dataclass
class RunOutcome:
    trace_id: str
    status: str           # ok | refused | error | needs_approval | needs_spec | cancelled | dry_run | abandoned
    output: str = ""
    events: int = 0
    spec: object | None = None
    route: object | None = None
    report: str = ""
    #: True when a stop beat this resume's claim: nothing ran, the row is `cancelled`. `status` stays `"error"`;
    #: read this first, or the outcome lands under the stop's bubble.
    stopped_underneath: bool = False
    #: The claim was lost to another resume, whose caller records the ending. `status` stays `"error"`.
    superseded_underneath: bool = False

    @property
    def ok(self) -> bool:
        return self.status.startswith("ok")

    @property
    def exit_code(self) -> int:
        if self.status in ("refused", "cancelled"):
            return 2
        return 0 if (self.ok or self.status == "dry_run") else 1


# `on_plan(spec, route, started_ts, memory_used)` runs after routing and before any spend; raise `Cancelled`
# to abandon. `started_ts` is passed so a hook agrees with `/runs`.
PlanHook = Callable[[object, object, int, list], None]
EventHook = Callable[[Event], None]
# `on_wait(model, seconds, until_ms[, reason])` runs inside a model call before the chain sleeps out a rate limit.
WaitHook = Callable[..., None]

