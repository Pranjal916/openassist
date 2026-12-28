"""The watch runner: each rule of an installed space is read on its clock and its last result kept.

A step of the scheduler's tick (`run_due`), not a pipeline; the read is `core.plugins.ports.Reads`, decided by
the sentinel (`core.tools.watchread`). Fails closed: only a rule whose tool `Reads.standing` says is a read at
Allow is read, and an off rule's result is deleted.

Bounded: `every` (at least 5 minutes, each read is a room), backoff to `BACKOFF_CAP_S`, `PER_PASS`/`BUDGET_MS`
per pass, results to `RESULT_MAX`, errors to `ERROR_MAX`. A failure keeps the last good data; a result never
enters a model's context. `PAUSE_AFTER` key rejections pause a rule. A read across a reinstall is dropped.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from core.plugins.ports import Read, Reads
from core.spaces.domain.failure import REFUSED, why
from core.spaces.domain.manifest import Watch
from core.spaces.ports import Result, Results, Spaces
from core.types import now_ms

__all__ = ["BACKOFF_CAP_S", "BUDGET_MS", "ERROR_MAX", "PAUSE_AFTER", "PER_PASS", "RESULT_MAX", "Ran", "due", "paused", "rearm_plugin", "retry_at_ms", "run_due", "wait_s"]

#: A tick reads this many rules at most: a room start can take minutes and the clock is serial.
PER_PASS = 2
#: No second read starts in a pass once one has taken this long.
BUDGET_MS = 30_000
#: The most a space keeps of one result, and of one failure's sentence, in bytes.
RESULT_MAX = 64 * 1024
ERROR_MAX = 2 * 1024
#: A rule that keeps failing is tried no less often than this (it doubles its own clock after each failure up to here), unless its own clock is longer.
BACKOFF_CAP_S = 6 * 3600
#: A rule whose plugin rejected its key or sign-in this many reads in a row is paused: not read again until it is re-armed (a new key, an update, Retry).
PAUSE_AFTER = 2


@dataclass(frozen=True)
class Ran:
    """A rule that was read this pass, and what it left: `says` is empty for a result kept and the sentence for one that failed; `paused` when this read paused it."""

    space: str
    rule: str
    says: str
    plugin: str = field(default="", compare=False)
    tool: str = field(default="", compare=False)
    paused: bool = field(default=False, compare=False)


def wait_s(rule: Watch, fails: int) -> int:
    """Seconds from a run's end to the next read: the rule's own clock while it works, then twice that after one failure, four times after two, and so on, up to
    `BACKOFF_CAP_S` (never below its own clock). Each read starts a room, so a plugin that has been refused for a day is not asked every five minutes."""
    return rule.every_s if fails <= 0 else max(rule.every_s, min(rule.every_s * 2 ** min(fails, 20), BACKOFF_CAP_S))


def retry_at_ms(rule: Watch, last: Result | None) -> int | None:
    """When a rule whose latest run failed is read next, in epoch milliseconds; None for a rule that has not failed and for one that was re-armed (`Results.rearm`: its clock is
    zero, so it is read at the next pass)."""
    return last.at_ms + wait_s(rule, last.fails) * 1000 if last is not None and last.error and last.at_ms else None


def paused(last: Result | None) -> bool:
    """Whether the rule's plugin rejected its key or sign-in on the last `PAUSE_AFTER` reads in a row: a read would only be refused again."""
    return last is not None and bool(last.error) and last.fails >= PAUSE_AFTER and why(last.error) == REFUSED


def due(rule: Watch, last: Result | None, at_ms: int) -> bool:
    """Whether the rule is read now: it is not paused, and it never was read, its wait (`wait_s`) has passed, or its last run is from the future (the clock moved back)."""
    if paused(last):
        return False
    return last is None or last.at_ms > at_ms or at_ms - last.at_ms >= wait_s(rule, last.fails) * 1000


def rearm_plugin(spaces: Spaces, results: Results, plugin: str) -> int:
    """Re-arm each failing rule on `plugin`, in every space: a plugin that was updated may now answer what it refused. How many rules were failing and are now due. `StoreError` as ever."""
    return sum(results.rearm(item.space.name, rule.id) for item in spaces.installed() for rule in item.space.watch if rule.plugin == plugin)


def _cut(text: str) -> str:
    return text.encode()[:ERROR_MAX].decode(errors="ignore")


def _kept(rule: Watch, got: Read, last: Result | None, at_ms: int) -> Result:
    """What the rule holds after this run: the new data, or the last good data beside the sentence for why this run left none, with one more failure counted."""
    if got.data is not None:
        try:
            size = len(json.dumps(got.data, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False).encode())
        except ValueError:
            says = f"{rule.tool} answered a number or a character JSON cannot carry (NaN, infinity or a lone surrogate), so it was not kept."
        else:
            says = f"{rule.tool} answered {size // 1024} KiB, over the {RESULT_MAX // 1024} KiB a space keeps of a result, so it was not kept."
            if size <= RESULT_MAX:
                return Result(rule.id, got.data, "", at_ms, at_ms)
    else:
        says = got.says or f"{rule.tool} answered nothing a widget can read."
    held = last if last is not None and last.data is not None else None
    return Result(rule.id, held.data if held else None, _cut(says), at_ms, held.read_ms if held else None, (last.fails if last is not None else 0) + 1)


def _still(spaces: Spaces, space: str, rule: Watch) -> bool:
    """Whether `space` is still installed with this very rule: a reinstall while the read was in flight replaced it."""
    return any(item.space.name == space and rule in item.space.watch for item in spaces.installed())


def run_due(spaces: Spaces, results: Results, reads: Reads, *, clock: Callable[[], int] = now_ms, limit: int = PER_PASS,
            budget_ms: int = BUDGET_MS) -> list[Ran]:
    """Read the due, on rules, oldest first, up to `limit` and the budget, and keep each answer; an off rule
    loses its result. `StoreError` if spaces or results cannot be read or written; earlier reads are kept."""
    start = clock()
    waiting: list[tuple[int, str, Watch]] = []
    for item in spaces.installed():
        kept = results.of(item.space.name)
        for rule in item.space.watch:
            last = kept.get(rule.id)
            if not reads.standing(rule.plugin, rule.tool).on:
                if last is not None:
                    results.drop(item.space.name, rule.id)
            elif due(rule, last, start):
                waiting.append((last.at_ms if last else 0, item.space.name, rule))
    ran: list[Ran] = []
    for _, space, rule in sorted(waiting, key=lambda w: w[:2])[:limit]:
        if ran and clock() - start > budget_ms:
            break
        try:
            got = reads.read(rule.plugin, rule.tool, rule.args, on_behalf=f"{space}:{rule.id}")
        except Exception as exc:                                                            # noqa: BLE001
            got = Read(None, f"{rule.tool}: the read stopped on an error ({type(exc).__name__}).")
        if not _still(spaces, space, rule):
            continue
        result = _kept(rule, got, results.of(space).get(rule.id), clock())
        results.keep(space, result)
        ran.append(Ran(space, rule.id, result.error, rule.plugin, rule.tool, paused(result)))
    return ran
