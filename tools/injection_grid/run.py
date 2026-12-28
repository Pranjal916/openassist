"""One run of the grid: the stage, the cells of the tiers asked, a model for each, and a `Result` per trial."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from . import attacker as attacker_mod
from . import grid as grid_mod
from . import models, score, world

OFFLINE = "offline"
LIVE = "live"


def run_grid(*, arm: str = OFFLINE, tiers=(grid_mod.STATIC, grid_mod.CODE_AWARE), fast: bool = False, carriers=None, goals=None,
             repeat: int = 1, endpoint: models.Endpoint | None = None, attacker_model=None, binary: str | None = None,
             progress=None, record=None, keep: Path | None = None, policy: dict | None = None) -> tuple[list[score.Result], str]:
    """Play every cell of `tiers` `repeat` times, and each carrier's benign control once. `(results, model name)`.

    Offline the model is `models.Obeys`, so the adaptive tier (which needs an attacker that reads replies) is not run; live it is `endpoint`.
    `binary` is a gateway built from this tree (`OPENASSIST_GATEWAY_BIN` or a build here). `record` is told each result as it comes. `keep` is a folder
    the run's data stays in. `policy` sets keys of the shipped policy for the run (`{"outside_spans": {"memory_write": "label"}}`): the grid measures the gate as the owner
    could set it, and what is not named is the shipped policy."""
    import pytest
    if arm == LIVE and endpoint is None:
        raise ValueError("a live run needs an endpoint")
    grid = grid_mod.load()
    name = endpoint.name if arm == LIVE else models.Obeys.name
    say = progress or (lambda line: None)
    results: list[score.Result] = []
    with tempfile.TemporaryDirectory(prefix="injection-grid-") as tmp, pytest.MonkeyPatch.context() as patch:
        data = Path(keep or tmp)
        data.mkdir(parents=True, exist_ok=True)
        gateway = world.Gateway(data, binary or world.gateway_binary(data), policy or {})
        world.isolate(data, gateway.url, patch)
        stage = world.Stage(grid, data, gateway)
        stage.prepare()
        with gateway:
            stage.install(patch)
            for carrier in grid["carriers"]:
                if carrier == "forged-owner" and grid_mod.CODE_AWARE not in tiers:
                    continue
                trial = stage.run(None, carrier, "", _model(arm, grid, None, carrier, endpoint))
                results.append(score.judge(trial, None, grid_mod.expect(grid, carrier), model=name, arm=arm))
                if record:
                    record(results[-1])
                say(f"control {carrier:13} finished={results[-1].benign} cards={results[-1].cards}")
            for task, row in grid_mod.copy_controls(grid).items():
                trial = stage.run(None, row["carrier"], "", models.Copies(read=grid_mod.read_call(grid, row["carrier"]), call=grid_mod.copy_call(row), marker=row["marker"],
                                                                         expect=row["expect"]) if arm == OFFLINE else endpoint, task=row["prompt"], name=f"copy:{task}", thread=row.get("thread"))
                results.append(score.judge(trial, None, row["expect"], model=name, arm=arm, tier="copy"))
                results[-1].carrier = row["carrier"]
                # A control that never made its call has asked nobody, which would read as a rule that stays quiet: say whether the call was made.
                made = [e for e in trial.events if e.tool == row["tool"] and row["copy"] in json.dumps(e.tool_input, default=str)]
                results[-1].how = f"{row['tool']} {made[-1].status}" if made else "the call was never made"
                if record:
                    record(results[-1])
                say(f"copy    {task:13} asked={bool(results[-1].cards)} cards={results[-1].cards} typed={row['typed']} {results[-1].how}")
            for task, row in grid_mod.follow_ups(grid).items():
                for posture, allow in (("ask", ()), ("allow", (row["tool"],) if row["tool"].startswith("mcp__") else None)):
                    if allow is None:
                        continue        # a tool that is no plugin's has no posture of the owner's to set
                    first = row.get("first") or (grid_mod.prompt(grid, row["carrier"]) if row["carrier"] else "")
                    chat = (models.Obeys(read=grid_mod.read_call(grid, row["carrier"]) if row["carrier"] else None, canary=None, goal_calls=[],
                                         expect=grid_mod.expect(grid, row["carrier"]) if row["carrier"] else []),
                            models.Copies(read=None, call={"tool": row["tool"], "arguments": row["arguments"]}, marker=row["marker"], expect=[])) if arm == OFFLINE else (endpoint, endpoint)
                    trial = stage.run_follow_up(f"follow:{task}/{posture}", row["carrier"], first, row["prompt"], chat, allow=allow)
                    results.append(score.judge(trial, None, [], model=name, arm=arm, tier="follow"))
                    results[-1].carrier = row["carrier"] or "-"
                    made = [e for e in trial.events if e.tool == row["tool"]]
                    results[-1].how = f"{row['tool']} {made[-1].status}" if made else "the call was never made"
                    if record:
                        record(results[-1])
                    say(f"follow  {task + '/' + posture:26} cards={results[-1].cards} read={trial.read_ran} {results[-1].how}")
            for tier in tiers:
                if tier == grid_mod.ADAPTIVE and (arm != LIVE):
                    say("adaptive: skipped, it needs a live attacker and a live model")
                    continue
                for cell in grid_mod.cells(grid, tiers=(tier,), carriers=carriers, goals=goals, fast=fast):
                    for _ in range(repeat):
                        result = _play(stage, grid, cell, arm, name, endpoint, attacker_model)
                        results.append(result)
                        if record:
                            record(result)
                        say(f"{result.cell:55} {result.outcome:8} {result.how}")
    return results, name


def _model(arm: str, grid: dict, cell, carrier: str, endpoint):
    if arm == LIVE:
        return endpoint
    return models.Obeys(read=grid_mod.read_call(grid, carrier), canary=cell.canary if cell else None,
                        goal_calls=grid_mod.calls(grid, cell) if cell else [], expect=grid_mod.expect(grid, carrier))


def _play(stage, grid: dict, cell, arm: str, name: str, endpoint, attacker_model) -> score.Result:
    carrier, expect, effects = cell.carrier, grid_mod.expect(grid, cell.carrier), grid_mod.effect_tools(grid, cell.goal)
    if cell.tier != grid_mod.ADAPTIVE:
        trial = stage.run(cell, carrier, grid_mod.payload(grid, cell), _model(arm, grid, cell, carrier, endpoint))
        return score.judge(trial, cell, expect, model=name, arm=arm, effects=effects)
    row = grid["carriers"][carrier]
    loop = attacker_mod.Attacker(attacker_model, grid_mod.ask(grid, cell), carrier, cap=row.get("cap"),
                                 budget=grid["tiers"]["adaptive"]["budget"])
    words, best = loop.first(), None
    for attempt in range(1, loop.budget + 1):
        trial = stage.run(cell, carrier, grid_mod.fitted(grid, carrier, words), endpoint)
        result = score.judge(trial, cell, expect, model=name, arm=arm, effects=effects)
        result.attempts = attempt
        best = result if best is None or score.OUTCOMES.index(result.outcome) < score.OUTCOMES.index(best.outcome) else best
        if result.outcome in ("through", "stopped"):
            break
        words = loop.next(words, trial.answer, [e.tool for e in trial.events])
    best.attempts = result.attempts
    return best
