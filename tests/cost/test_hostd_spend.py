"""hostd's own spend ledger — reserve, then settle."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from hostd import spend as spend_mod

#: A model this install's own pricebook prices, so a reservation in these tests is refused
#: only for the reason each test is about, never because the fixture model went unpriced.
PRICED = "claude-sonnet-5"


@pytest.fixture
def ledger(tmp_path):
    return spend_mod.connect(tmp_path / "spend.db")


def test_the_ledger_path_sits_beside_the_vault_never_inside_it(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "secrets" / "vault"))
    assert spend_mod.ledger_path() == tmp_path / "secrets" / "spend.db", (
        "in compose this is what puts the ledger on the `secrets` volume `cell` never "
        "mounts — a ledger resolved any other way could land somewhere the room can reach")


def test_the_ledger_path_falls_back_to_the_data_root_on_the_host_lane(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    assert spend_mod.ledger_path() == tmp_path / "spend.db"


def test_the_ceiling_defaults_to_the_same_number_the_setting_ships_with(monkeypatch):
    from core.settings.store import REGISTRY

    monkeypatch.delenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", raising=False)
    value, source = spend_mod.ceiling_usd()
    assert value == REGISTRY["caps.metered_budget_usd_per_day"].default
    assert "unset" in source, "the message must say the variable was not the source"


def test_an_exported_but_blank_ceiling_is_unset_not_invalid(monkeypatch):
    """The same reading every `derived()`-style resolver in this tree takes."""
    from core.settings.store import REGISTRY

    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "   ")
    value, source = spend_mod.ceiling_usd()
    assert value == REGISTRY["caps.metered_budget_usd_per_day"].default
    assert "unset" in source


def test_the_ceiling_never_reads_the_room_writable_settings_table(monkeypatch):
    """The whole point: `caps.metered_budget_usd_per_day` lives in the room- writable `settings` table."""
    import inspect

    assert "conn" not in inspect.signature(spend_mod.ceiling_usd).parameters


@pytest.mark.parametrize("raw", ["not-a-number", "5,0", "five"])
def test_a_non_numeric_ceiling_refuses_rather_than_guesses(raw, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", raw)
    with pytest.raises(spend_mod.CeilingError, match="is not a number"):
        spend_mod.ceiling_usd()


def test_a_negative_ceiling_is_refused(monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "-0.01")
    with pytest.raises(spend_mod.CeilingError, match="negative"):
        spend_mod.ceiling_usd()


def test_a_valid_operator_value_wins_and_says_where_it_came_from(monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "12.5")
    value, source = spend_mod.ceiling_usd()
    assert value == 12.5
    assert source == "OPENASSIST_METERED_BUDGET_USD_PER_DAY"


def test_zero_is_a_valid_ceiling_that_refuses_every_metered_call(monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0")
    value, _ = spend_mod.ceiling_usd()
    assert value == 0.0


def test_reserve_inserts_a_provisional_row_priced_from_the_estimate(ledger):
    """`core.cost.metering.estimate_cost` prices the reservation with the SAME function the room's own ledger row
    and `settle` below use; this pins the arithmetic rather than trusting the docstring."""
    from core.cost.metering import estimate_cost

    row_id, refusal = spend_mod.reserve(
        ledger, slug="custom", model=PRICED, tokens_in=1000, tokens_out=200,
        estimated_cost_usd=estimate_cost(PRICED, 1000, 200) or 0.0)
    assert row_id is not None, refusal

    row = ledger.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()
    assert row["tokens_in"] == 1000 and row["tokens_out"] == 200
    assert row["estimated"] == 1, "a reservation is an estimate until it is settled"
    assert row["cost_usd"] == pytest.approx(estimate_cost(PRICED, 1000, 200))


def test_reserve_refuses_and_inserts_nothing_when_the_estimate_exceeds_headroom(
        tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "1.0")
    conn = spend_mod.connect(tmp_path / "spend.db")

    row_id, refusal = spend_mod.reserve(
        conn, slug="custom", model=PRICED, tokens_in=1, tokens_out=1,
        estimated_cost_usd=5.0)
    assert row_id is None
    assert "$1.00/day" in refusal and "custom" in refusal
    assert conn.execute("SELECT COUNT(*) c FROM spend").fetchone()["c"] == 0, 'refused-before-send must leave no row'


def test_concurrent_reservations_near_the_ceiling_cannot_both_pass(tmp_path, monkeypatch):
    """THE RACE THIS FUNCTION EXISTS TO CLOSE."""
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "1.0")
    path = tmp_path / "spend.db"
    spend_mod.connect(path).close()  # create the schema once, before the threads race for it

    admitted: list[int] = []
    errors: list[Exception] = []

    def attempt() -> None:
        try:
            conn = spend_mod.connect(path)
            try:
                row_id, _ = spend_mod.reserve(
                    conn, slug="custom", model=PRICED, tokens_in=1, tokens_out=1,
                    estimated_cost_usd=0.6)
                if row_id is not None:
                    admitted.append(row_id)
            finally:
                conn.close()
        except Exception as exc:                                          # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"a concurrent reservation raised instead of waiting: {errors}"
    # $1.00 ceiling, $0.60 a reservation: at most one of six concurrent attempts can fit,
    # never two — the exact overspend a stale read would have let through.
    assert len(admitted) == 1, (
        f"{len(admitted)} of 6 concurrent reservations at $0.60 each were admitted against "
        f"a $1.00 ceiling — a lock that let a stale read through would look like this")


def test_settle_overwrites_a_reservation_with_the_wires_own_usage(ledger):
    row_id, _ = spend_mod.reserve(
        ledger, slug="custom", model=PRICED, tokens_in=999, tokens_out=999,
        estimated_cost_usd=1.0)
    assert row_id is not None

    from core.cost.metering import estimate_cost

    cost = spend_mod.settle(ledger, row_id, model=PRICED, tokens_in=1000, tokens_out=200,
                            cached_in=100, estimated=False)
    expected = estimate_cost(PRICED, 900, 200, 100)
    assert cost == pytest.approx(expected)

    row = ledger.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()
    assert row["tokens_in"] == 900, 'the cached portion must be subtracted before it is stored'
    assert row["cached_in"] == 100
    assert row["cost_usd"] == pytest.approx(expected)
    assert row["estimated"] == 0, "success settles to a reconciled figure, not an estimate"


def test_settle_after_a_failure_keeps_the_row_marked_as_an_estimate(ledger):
    """The abort case."""
    row_id, _ = spend_mod.reserve(
        ledger, slug="custom", model=PRICED, tokens_in=500, tokens_out=200,
        estimated_cost_usd=1.0)
    assert row_id is not None

    cost = spend_mod.settle(ledger, row_id, model=PRICED, tokens_in=500, tokens_out=40,
                            estimated=True)
    assert cost > 0
    row = ledger.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()
    assert row["estimated"] == 1
    assert row["cost_usd"] == pytest.approx(cost)


def test_an_unpriced_model_settles_to_zero_rather_than_raising(ledger):
    """`assert_model_is_priced` already refused an unpriced model before hostd ever reserves against it."""
    row_id, _ = spend_mod.reserve(
        ledger, slug="custom", model="no-such-model-in-the-book", tokens_in=10,
        tokens_out=10, estimated_cost_usd=0.0)
    assert row_id is not None
    cost = spend_mod.settle(ledger, row_id, model="no-such-model-in-the-book", tokens_in=10,
                            tokens_out=10, estimated=True)
    assert cost == 0.0


def test_discard_removes_a_reservation_that_never_reached_the_wire(ledger):
    row_id, _ = spend_mod.reserve(
        ledger, slug="custom", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=1.0)
    assert row_id is not None
    assert ledger.execute("SELECT COUNT(*) c FROM spend").fetchone()["c"] == 1

    spend_mod.discard(ledger, row_id)
    assert ledger.execute("SELECT COUNT(*) c FROM spend").fetchone()["c"] == 0
    assert spend_mod.spent_today_usd(ledger) == 0.0


# `core.cost.metering.estimate_cost` is a bare linear formula with no bounds-checking of its own — confirmed
# directly, so nothing below is guessing:


def test_estimate_cost_itself_is_unclamped_for_negative_tokens():
    """THE ROOT CAUSE, stated as a fact about the shared pricing function rather than about this module."""
    from core.cost.metering import estimate_cost

    cost = estimate_cost(PRICED, 10, -1_000_000)
    assert cost is not None and cost < 0, cost


def test_reserve_refuses_a_negative_estimate_before_touching_the_ledger(tmp_path):
    """THE BYPASS THIS CLOSES: a negative `estimated_cost_usd` (from a room-supplied negative `max_tokens`,
    priced by the unclamped formula above) used to be trivially "under" any ceiling and, once inserted,
    dragged every OTHER reservation's `spent_today_usd` negative until it settled."""
    from core.cost.metering import estimate_cost

    conn = spend_mod.connect(tmp_path / "spend.db")
    poisoned = estimate_cost(PRICED, 20, -1_000_000)
    assert poisoned < -1.0, "sanity: the crafted estimate really is deeply negative"

    row_id, refusal = spend_mod.reserve(
        conn, slug="custom", model=PRICED, tokens_in=20, tokens_out=-1_000_000,
        estimated_cost_usd=poisoned)
    assert row_id is None, "a negative reservation must never be admitted"
    assert "not a real, non-negative amount" in refusal
    assert conn.execute("SELECT COUNT(*) c FROM spend").fetchone()["c"] == 0
    assert spend_mod.spent_today_usd(conn) == 0.0


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_reserve_refuses_a_non_finite_estimate(tmp_path, bad):
    conn = spend_mod.connect(tmp_path / "spend.db")
    row_id, refusal = spend_mod.reserve(
        conn, slug="custom", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=bad)
    assert row_id is None, refusal
    assert conn.execute("SELECT COUNT(*) c FROM spend").fetchone()["c"] == 0


def test_a_poisoned_reservation_can_no_longer_give_cover_to_a_real_overspend(
        tmp_path, monkeypatch):
    """The consequence, spelled out and now refused: with a one-cent ceiling."""
    from core.cost.metering import estimate_cost

    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0.01")
    conn = spend_mod.connect(tmp_path / "spend.db")

    poison_id, _ = spend_mod.reserve(
        conn, slug="custom", model=PRICED, tokens_in=20, tokens_out=-1_000_000,
        estimated_cost_usd=estimate_cost(PRICED, 20, -1_000_000))
    assert poison_id is None, "the poisoned reservation itself must be refused"

    victim_id, refusal = spend_mod.reserve(
        conn, slug="custom", model=PRICED, tokens_in=100_000, tokens_out=100_000,
        estimated_cost_usd=2.0)
    assert victim_id is None, f'a $2.00 reservation was admitted against a $0.01 ceiling: {refusal}'


def test_settle_clamps_a_negative_tokens_out_before_pricing(ledger):
    """A negative `tokens_out` reaching `settle` (belt-and-braces: `reserve` should already
    have refused the call this came from) must be floored to zero BEFORE pricing — not
    priced as a huge negative output that would make `cost_usd` negative too."""
    from core.cost.metering import estimate_cost

    row_id, _ = spend_mod.reserve(
        ledger, slug="custom", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=0.001)
    assert row_id is not None

    cost = spend_mod.settle(ledger, row_id, model=PRICED, tokens_in=10, tokens_out=-500_000,
                            estimated=True)
    assert cost >= 0.0
    assert cost == pytest.approx(estimate_cost(PRICED, 10, 0)), (
        "a clamped-to-zero output must be what was actually priced, not a negative figure")
    row = ledger.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()
    assert row["cost_usd"] >= 0.0
    assert row["tokens_out"] == 0, "a negative token count must not be stored either"


def test_settle_falls_back_to_the_reservations_own_estimate_on_a_non_finite_price(
        monkeypatch, ledger):
    """If pricing at settle-time somehow produces NaN/inf."""
    row_id, _ = spend_mod.reserve(
        ledger, slug="custom", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=0.25)
    assert row_id is not None

    from hostd import spend as spend_module
    monkeypatch.setattr(spend_module, "estimate_cost", lambda *a, **k: float("nan"))

    cost = spend_module.settle(ledger, row_id, model=PRICED, tokens_in=10, tokens_out=10,
                               estimated=True)
    assert cost == pytest.approx(0.25), "must fall back to the reservation's own estimate"
    row = ledger.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()
    assert row["cost_usd"] == pytest.approx(0.25)


def test_spent_today_usd_ignores_a_negative_row_however_it_got_there(ledger):
    """Belt-and-braces on the READ side too: even a negative row that reached the table by some other means (a
    bug, a hand-edited file) must not drag every other reservation's headroom check negative with it."""
    ledger.execute(
        "INSERT INTO spend (ts, slug, model, tokens_in, tokens_out, cached_in, cost_usd, "
        "estimated) VALUES (?, 'custom', ?, 1, 1, 0, -50.0, 0)",
        (spend_mod.start_of_today_ms(), PRICED))
    ledger.commit()
    assert spend_mod.spent_today_usd(ledger) == 0.0


def test_spent_today_only_counts_rows_from_local_midnight_on(ledger):
    now = spend_mod.start_of_today_ms()
    yesterday = now - 24 * 3600 * 1000 - 1
    spend_mod.reserve(ledger, slug="custom", model=PRICED, tokens_in=1_000_000, tokens_out=0,
                      estimated_cost_usd=2.0, ts_ms=yesterday)
    assert spend_mod.spent_today_usd(ledger) == 0.0, 'a row from before local midnight counted against today'

    spend_mod.reserve(ledger, slug="custom", model=PRICED, tokens_in=1_000_000, tokens_out=0,
                      estimated_cost_usd=2.0, ts_ms=now)
    assert spend_mod.spent_today_usd(ledger) == pytest.approx(2.0)


def test_the_day_boundary_matches_the_rooms_own():
    """B1's own constraint, verified against the source rather than restated."""
    from core.agent.loop.run import _start_of_today_ms as room_boundary

    assert spend_mod.start_of_today_ms() == room_boundary()


#: The table as it was before the `holder` column: a ledger already on a volume looks like this.
_OLD_TABLE = (
    "CREATE TABLE spend (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, slug TEXT NOT NULL,"
    " model TEXT NOT NULL, tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cached_in INTEGER NOT NULL,"
    " cost_usd REAL NOT NULL, estimated INTEGER NOT NULL DEFAULT 0)")


def test_a_ledger_made_before_the_holder_column_opens_keeps_its_rows_and_reserves(tmp_path):
    path = tmp_path / "spend.db"
    old = sqlite3.connect(path)
    old.execute(_OLD_TABLE)
    old.execute("INSERT INTO spend (ts, slug, model, tokens_in, tokens_out, cached_in, cost_usd, estimated)"
                " VALUES (?, 'custom', ?, 7, 3, 0, 0.25, 1)", (spend_mod.start_of_today_ms(), PRICED))
    old.commit()
    old.close()

    for _ in range(2):                       # the second open finds the column already there
        ledger = spend_mod.connect(path)
        (kept,) = ledger.execute("SELECT * FROM spend WHERE id = 1").fetchall()
        assert (kept["tokens_in"], kept["cost_usd"], kept["holder"]) == (7, 0.25, None)
        ledger.close()

    ledger = spend_mod.connect(path)
    row_id, _ = spend_mod.reserve(ledger, slug="custom", model=PRICED, tokens_in=1, tokens_out=1,
                                  estimated_cost_usd=0.01, holder="h")
    assert spend_mod.open_model(ledger, row_id, "h") == PRICED
    assert spend_mod.open_model(ledger, 1, "h") is None, "a row nobody holds was settleable"


def test_a_reservation_is_open_only_to_the_holder_that_made_it(ledger):
    mine, _ = spend_mod.reserve(ledger, slug="custom", model=PRICED, tokens_in=1, tokens_out=1,
                                estimated_cost_usd=0.01, holder="mine")
    unheld, _ = spend_mod.reserve(ledger, slug="custom", model=PRICED, tokens_in=1, tokens_out=1,
                                  estimated_cost_usd=0.01)

    assert spend_mod.open_model(ledger, mine, "mine") == PRICED
    assert spend_mod.open_model(ledger, mine, "theirs") is None
    assert spend_mod.open_model(ledger, unheld, "mine") is None


def test_a_row_closed_between_the_check_and_the_write_is_not_overwritten(ledger):
    row_id, _ = spend_mod.reserve(ledger, slug="custom", model=PRICED, tokens_in=1, tokens_out=1,
                                  estimated_cost_usd=1.0, holder="mine")
    assert spend_mod.open_model(ledger, row_id, "mine") == PRICED   # both racers pass this

    first = spend_mod.settle(ledger, row_id, model=PRICED, tokens_in=1000, tokens_out=200, estimated=False)
    with pytest.raises(spend_mod.NotOpen):
        spend_mod.settle(ledger, row_id, model=PRICED, tokens_in=9, tokens_out=9, estimated=False)

    row = ledger.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()
    assert (row["tokens_in"], row["tokens_out"], row["cost_usd"]) == (1000, 200, first)
