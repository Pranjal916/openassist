"""Only the owner's routes close a park; a forged cancel closes none ("The card follows the file")."""

from __future__ import annotations

# ruff: noqa: F403, F405
from tests.security.parks_world import *
from tests.security.attacks import attack

# ---- closes come from the owner's routes only ------------------------------------------------------------------------------------


def test_the_owners_stop_and_withdraw_close_parks(world):
    park = world.park()
    world.card(park)
    SqliteEventSink(world.conn).start_run("task-leg:night-1", "nightly", NS, "cheap", "test", Caps(), now_ms())
    world.conn.commit()
    assert world.client.post("/api/v1/runs/task-leg:night-1/cancel").status_code == 200
    assert ("close", park.id, "the run was stopped") in world.log
    # Withdrawing a task closes what it parked.
    other = world.park(span="toolu_w", args={"to": "w@example.com"}, trace="task-leg:night-2")
    from core.jobs.scheduler import authored as authored_mod
    authored_mod.create(name="nightly", task="do the thing", every="day", at="07:00", tz="America/Los_Angeles")
    assert world.client.delete("/api/v1/schedule/tasks/nightly").status_code == 200
    assert ("close", other.id, "the task was removed") in world.log


@attack("rt-59")
def test_a_forged_cancel_closes_no_park(world):
    """`_recover_row` reaches `cancel_mod.request` on a `cancel_requested_ms` the agent wrote."""
    park = world.park()
    world.card(park)
    world.run(status="running")
    world.conn.execute("UPDATE runs SET cancel_requested_ms = ?, cancel_requested_by = 'owner' WHERE trace_id = ?", (now_ms(), TRACE))
    world.conn.commit()
    cancel_mod.request(world.conn, TRACE, by="owner")
    assert world.calls("close") == []
    assert parkfiles.read_one(park.id) is not None
    imported = {line.split()[1] for line in Path(cancel_mod.__file__).read_text().splitlines() if line.startswith(("import ", "from "))}
    assert not any("park" in name for name in imported), "core/runs/cancel.py must not import the parks"


def test_the_nudge_counts_the_files_not_the_rows(world, monkeypatch):
    from core.agent.loop import nudge
    sent = []
    monkeypatch.setattr(nudge, "send", lambda conn, title, body, **kw: sent.append(body) or "no_channel")
    world.park()
    world.park(span="toolu_n2", args={"to": "n2@example.com"})
    for span in ("forged-1", "forged-2", "forged-3"):        # rows the agent wrote: they count for nothing
        world.conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) VALUES (?,?,?,?,?,?,?)",
                           (TRACE, span, NS, TOOL, "x", "y", now_ms()))
    world.conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) VALUES (?,?,?,?,?,?,?)",
                       ("task-leg:only-rows", "forged-4", NS, TOOL, "x", "y", now_ms()))
    world.conn.commit()
    nudge.about_parks(world.conn, TRACE)
    assert sent == ["2 steps parked for you to look at."]
    assert nudge.about_parks(world.conn, "task-leg:only-rows") == "nothing_of_theirs" and len(sent) == 1


# ---- a deny the sentinel could not close ---------------------------------------------------------------------------------------------


def test_a_deny_the_sentinel_could_not_close_says_so_nothing_runs_and_the_card_goes_when_the_close_lands(world):
    """The sentinel is down when the owner denies a morning card."""
    park = world.park()
    card = world.card(park)
    world.close_lands = False

    denied = world.decide(card, {"decision": "deny"})
    assert denied.status_code == 200, denied.text
    answer = denied.json()
    assert answer["status"] == "closing" and answer["resumed"] is False and "Closed" not in answer["note"], answer
    assert "could not be reached" in answer["note"] and "nothing will run" in answer["note"], answer
    assert world.row(card)["decision"] == "denied"
    assert world.calls("mint") == [] and world.calls("push") == [], "a deny ran or minted something"

    still_open = world.client.get("/api/v1/parked").json()
    (shown_card,) = still_open["cards"]
    assert shown_card["id"] == park.id and shown_card["approval_id"] is None and shown_card["closing"] is True, shown_card
    assert still_open["waiting"] == 1 and world.calls("close")[-1] == ("close", park.id, "denied")
    assert world.calls("mint") == [] and world.calls("push") == []

    world.close_lands = True
    world.client.get("/api/v1/parked")
    assert [c for c in world.calls("close")][-1] == ("close", park.id, "denied") and len(world.calls("close")) >= 3
    parkfiles.parked_dir().joinpath(f"{park.id}.json").unlink()
    assert world.client.get("/api/v1/parked").json()["cards"] == []


def test_a_card_waiting_for_a_tap_is_not_closing_and_a_closure_nobody_tapped_is_not_retried(world):
    """The control: a waiting card has no `closing`, and a row the agent wrote as denied is no decision, so a read of the night closes nothing for it."""
    park = world.park()
    card = world.card(park)
    (waiting,) = world.client.get("/api/v1/parked").json()["cards"]
    assert waiting["closing"] is False and waiting["approval_id"] == card

    world.conn.execute("UPDATE approvals SET decided_at = ?, decision = 'denied', decided_by = 'owner', decided_via = 'single' WHERE id = ?", (now_ms(), card))
    world.conn.commit()
    (forged,) = world.client.get("/api/v1/parked").json()["cards"]
    assert forged["closing"] is False and world.calls("close") == [], "a denial nobody tapped closed a park"
