"""Curate follow-ups from the gh-581 interim review: a mid-run exception keeps the run's decisions."""

from __future__ import annotations

import pytest

from core.memory.app import curate as curate_mod
from core.memory.adapters import folder
from core.memory.app import pending as pending_mod
from tests.doubles import scripted_asker, write_note
from tests.memory.test_curate import DAY, Scripted, _day_with, mem  # noqa: F401


def _two_promotions():
    return Scripted({"promote": [
        {"from": "D1", "claim": "The NAS is called wrenlow.", "quote": "The NAS is called wrenlow"},
        {"from": "D2", "claim": "The printer is called inky.", "quote": "The printer is called inky"},
    ], "supersede": []})


@pytest.mark.parametrize("error", [OSError("disk full"), curate_mod.sw.SafeWriteError("refused")])
def test_a_write_that_raises_mid_run_keeps_the_decisions_already_made(mem, monkeypatch, error):
    _day_with(mem, "The NAS is called wrenlow", "The printer is called inky")
    real, calls = pending_mod.hold, []

    def flaky(*args, **kwargs):
        calls.append(kwargs["claim"])
        if len(calls) == 2:
            raise error
        return real(*args, **kwargs)

    monkeypatch.setattr(pending_mod, "hold", flaky)
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(_two_promotions()),
                             attended=False)
    assert type(error).__name__ in done.failed
    assert [d["claim"] for d in done.decisions] == ["The NAS is called wrenlow."]
    assert done.decisions[0]["decision"] == curate_mod.PENDING_HELD
    assert "The NAS is called wrenlow." in folder.read(folder.PENDING_FILE)


def test_the_negative_control_the_same_run_without_the_error_has_no_failure(mem):
    _day_with(mem, "The NAS is called wrenlow", "The printer is called inky")
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(_two_promotions()),
                             attended=False)
    assert done.failed == "" and done.pending == 2


def test_a_held_supersede_records_the_claim_that_replaces_it(mem):
    write_note("MEMORY.md", "# MEMORY\n- The NAS is at 10.123.0.12 — curation, from "
                            "memory/2026-09-20.md")
    _day_with(mem, "The NAS moved to 10.123.0.40")
    model = Scripted({"promote": [], "supersede": [{"memory": "M1", "by": "D1"}]})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(model),
                             attended=False)
    held = [line for line in folder.read(folder.PENDING_FILE).splitlines()
            if line.startswith("- supersede:")]
    assert len(held) == 1
    assert "The NAS is at 10.123.0.12" in held[0] and "The NAS moved to 10.123.0.40" in held[0]
    assert done.decisions == [{"claim": "The NAS is at 10.123.0.12",
                               "decision": curate_mod.PENDING_HELD, "audit_id": ""}]
