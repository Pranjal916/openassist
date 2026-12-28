"""The ledger — what ran, what it cost, and where the tokens went.

    cost             = sum(cost) over the window, the owner's work only
    overhead cost    = the same, for the control plane thinking about its own work
    cache efficiency = cache_read / total input tokens
    by model         = the same three, per model that actually ran

REWRITTEN, and the thing it stopped computing was its
headline. It read:

    value delivered (at market) = sum(baseline_cost)
    actually paid               = amortized flat fee + sum(actual_cost)
    efficiency multiplier       = value delivered / actually paid

That was an honest measure of a real thing while two lanes existed — a flat-rate plan
where marginal cost genuinely was zero, and a metered one where it was not. This product
does not model a subscription: there is one lane, `actual_cost` and `baseline_cost` were
the same number wearing two names, and their ratio is 1.0 forever. A headline that cannot
move is not a headline. `docs/specs/1-model-lane.md` ("One cost number.") carries the argument and the trigger that would
reverse it; migration 074 collapsed the columns.

WHAT SURVIVED AND WHY. Cache efficiency is untouched — it was never about lanes, and it is
still the honest measure of a long conversation. The overhead split (migration 051) is
untouched for the same reason: what the control plane spends thinking about its own work,
as against doing the owner's, is a real distinction under any pricing story and it is the
one number here that is meant to be pushed down. What is gone as of the grading estate's
deletion is quality: it was read from the last bench run, nothing runs a bench any more,
and a field that can only ever answer None is a column of nothing on a screen.

AND WHAT REPLACES THE HEADLINE: a breakdown by model. "What did this cost" is answerable
without a yardstick, and "which model spent it" is the question a person actually acts on —
the Ledger screen was reaching for it through the multiplier the whole time.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from core.cost import pricestate
from core.util import stayed

@dataclass
class ModelSpend:
    """One model's share of a window. The breakdown that replaced the multiplier."""

    model: str
    calls: int
    tokens_in: int
    tokens_out: int
    cost: float
    #: What `cost` may say (`core/cost/pricestate.py`): `local` the model ran here, `unpriced` its calls left for an endpoint declared free of
    #: charge (or recorded no place), so its $0 is no price.
    price: str = "priced"


@dataclass
class Ledger:
    window_start_ms: int
    window_end_ms: int
    runs: int
    model_calls: int
    tool_calls: int
    tokens_in: int
    tokens_out: int
    cache_read: int
    cache_write: int
    #: What the owner's work cost over the window: one number (it was
    #: once `value_delivered` and `marginal_paid`, whose ratio was the headline).
    cost: float = 0.0
    local_runs: int = 0
    # WHAT THE CONTROL PLANE SPENT THINKING ABOUT ITS OWN WORK, held apart from the number
    # above rather than folded into it. Sixteen call sites — the judge, the critic,
    # compaction, the presenter and the rest — wrote no event row at all until migration
    # 051, and the naive fix (meter them, let the existing sum pick them up) would have
    # charged the owner's column for our own thinking. An error running in the direction
    # that flatters us is the one to be least generous about. Separate, visible, reducible —
    # and untouched by the one-column ruling, because this split was never about lanes.
    overhead_calls: int = 0
    overhead_cost: float = 0.0
    #: Per model, biggest spender first. Empty on a window with no model calls in it.
    by_model: list[ModelSpend] = field(default_factory=list)
    #: Rows that name no model and carried no tokens: a run that stopped before any model was asked (a refused start, a stop). They are not a model's calls, so
    #: they are counted here and not under a model called "unknown".
    unanswered_calls: int = 0

    @property
    def window_days(self) -> float:
        return max((self.window_end_ms - self.window_start_ms) / 86_400_000, 0.0)

    @property
    def overhead_share(self) -> float | None:
        """Overhead as a fraction of the work it served.

        The denominator is `cost`, not `cost + overhead_cost`: the question is "what does
        running this control plane cost, per dollar of work it does for you", and a share of
        the total would SHRINK as overhead grew — the wrong direction for a number whose
        whole purpose is to be pushed down.
        """
        return self.overhead_cost / self.cost if self.cost > 0 else None

    @property
    def total_input(self) -> int:
        return self.tokens_in + self.cache_read + self.cache_write

    @property
    def cache_efficiency(self) -> float | None:
        return self.cache_read / self.total_input if self.total_input else None

    def narrative(self) -> str:
        """The window as a sentence rather than a column of figures.

        `$4.10` is a number you have to place. "You spent $4.10 across 112 runs, 71% of it on
        one model" is the same fact stated the way it is read, and it names the two levers
        this system actually pulls — cache reuse and local routing.

        IT USED TO SELL THE MULTIPLIER, and the shape of that sentence is worth recording
        because it is what the ruling removed: *"you delivered $412 of work at API list rates
        and paid $100 — that is 4.10x"*. Every clause of it was arithmetic over a
        counterfactual, and the counterfactual was a second lane that no longer exists.

        Deliberately honest when there is nothing to report: a plane carrying no traffic says
        so instead of printing an impressive-looking $0.00.
        """
        # Runs are windowed by start, events by time: a run begun before the window can
        # still bill inside it, so "nothing ran" needs the spend to be nil as well.
        if self.runs == 0 and not (self.model_calls or self.overhead_calls):
            return "Nothing has run through the control plane yet, so there is nothing to cost."

        run_word = "run" if self.runs == 1 else "runs"
        parts = [f"This period you spent ${self.cost:,.2f}"
                 + (f" across {self.runs} {run_word}." if self.runs else ".")]
        if self.by_model:
            top = self.by_model[0]
            share = (top.cost / self.cost) if self.cost > 0 else 0.0
            parts.append(
                f"{top.model} is the largest single line at ${top.cost:,.2f}"
                + (f" — {share:.0%} of it." if share else "."))
        if self.cache_efficiency is not None:
            parts.append(
                f"{self.cache_efficiency:.0%} of every input token was served from cache "
                f"rather than re-billed.")
        if self.local_runs:
            parts.append(
                f"{self.local_runs / self.runs:.0%} of runs went to a model on this machine "
                f"and cost nothing at all.")
        if self.overhead_share is not None:
            parts.append(
                f"{self.overhead_share:.0%} on top of that was the control plane thinking "
                f"about its own work.")
        elif self.overhead_cost > 0:
            # No billable work ran beneath it, so there is no share to name — but the
            # dollars are real. A local-only window whose judge billed $0.25 must not
            # report "you spent $0.00" and say nothing else.
            parts.append(
                f"The control plane spent ${self.overhead_cost:,.2f} thinking about its "
                f"own work on top of ${self.cost:,.2f} of work for you.")
        # The honest caveat, in the same breath as the number rather than in a footnote: a
        # cost computed over runs nobody checked says nothing about whether the money bought
        # anything, and nothing in this build scores them.
        parts.append("Nothing here says the work was any GOOD — this is what was spent, "
                     "not what it bought.")
        return " ".join(parts)


def month_start_ms(now_ms: int) -> int:
    now = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc)
    return int(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def compute(
    conn: sqlite3.Connection,
    since_ms: int,
    until_ms: int,
) -> Ledger:
    """The window, from the events table — plus the runs table for the run counts.

    THE SIGNATURE LOST `monthly_usd`, and the two environment variables behind it went with
    it — the monthly plan fee and its older spelling, plus their plan-name siblings.
    They existed to amortize a flat fee into the multiplier's denominator. There
    is no denominator; a monthly fee is a fact about the owner's billing relationship with
    somebody else, and this product does not model it. A deployment with those still set in
    its `.env` is now simply ignoring them, which is the correct behaviour for a lever that
    no longer moves anything.
    """
    row = conn.execute(
        """
        SELECT
          COUNT(*)                                                   AS n,
          COALESCE(SUM(kind = 'model_call'), 0)                      AS model_calls,
          COALESCE(SUM(kind = 'tool_call'), 0)                       AS tool_calls,
          COALESCE(SUM(tokens_in), 0)                                AS tokens_in,
          COALESCE(SUM(tokens_out), 0)                               AS tokens_out,
          COALESCE(SUM(cache_read), 0)                               AS cache_read,
          COALESCE(SUM(cache_write), 0)                              AS cache_write,
          -- THE OWNER'S WORK ONLY. `overhead = 1` is the control plane thinking about its
          -- own work -- the judge, the critic, compaction -- which is real spend and is NOT
          -- work done for the owner. NULL is the historical default and means the owner's: every
          -- row written before migration 051 came from an adapter turn on a real run, so
          -- this decomposition leaves the past ledger unchanged to the cent.
          COALESCE(SUM(CASE WHEN COALESCE(overhead, 0) = 0 THEN cost END), 0.0)  AS cost,
          COALESCE(SUM(overhead = 1), 0)                             AS overhead_calls,
          COALESCE(SUM(CASE WHEN overhead = 1 THEN cost END), 0.0)   AS overhead_cost
        FROM events WHERE ts >= ? AND ts <= ?
        """,
        (since_ms, until_ms),
    ).fetchone()

    # THE BREAKDOWN THAT REPLACED THE HEADLINE. Owner's work only, for the same reason the
    # total above is: a person reading "which model spent this" is asking about what they
    # asked for, and mixing the judge's own calls into that line would answer a question
    # nobody posed. Biggest first, because the first row is the one that gets acted on.
    #
    # A LOCAL MODEL APPEARS HERE AT $0.00 rather than being filtered out, and that is the
    # point: it ran, it did work, and it cost nothing. Dropping the row would hide the one
    # fact this product most wants to show.
    prices = pricestate.read(conn, "e.ts >= ? AND e.ts <= ? AND e.kind = 'model_call' AND COALESCE(e.overhead, 0) = 0",
                             (since_ms, until_ms), key="e.model")
    by_model = [
        ModelSpend(model=str(r["model"]), calls=int(r["calls"]),
                   tokens_in=int(r["tokens_in"] or 0), tokens_out=int(r["tokens_out"] or 0),
                   cost=float(r["cost"] or 0.0), price=prices.get(str(r["model"]), {}).get("price", "priced"))
        for r in conn.execute(
            """
            SELECT model,
                   COUNT(*)                        AS calls,
                   COALESCE(SUM(tokens_in), 0)     AS tokens_in,
                   COALESCE(SUM(tokens_out), 0)    AS tokens_out,
                   COALESCE(SUM(cost), 0.0)        AS cost
              FROM events
             WHERE ts >= ? AND ts <= ? AND kind = 'model_call'
               AND COALESCE(overhead, 0) = 0
               -- A CALL THAT ANSWERED NAMES THE MODEL THAT RAN IT AND CARRIES TOKENS. A row with neither is a run's closing row (a stop, a refused
               -- start): bookkeeping, not a model's spend, and it used to surface as "unknown" or as the chain's alias ("auto").
               AND COALESCE(model, '') <> ''
               AND COALESCE(tokens_in, 0) + COALESCE(tokens_out, 0) + COALESCE(cache_read, 0) > 0
             GROUP BY model
             ORDER BY cost DESC, calls DESC
            """, (since_ms, until_ms)).fetchall()
    ]

    unanswered = conn.execute(
        "SELECT COUNT(*) FROM events WHERE ts >= ? AND ts <= ? AND kind = 'model_call' AND COALESCE(overhead, 0) = 0 AND COALESCE(model, '') = '' "
        "AND COALESCE(tokens_in, 0) + COALESCE(tokens_out, 0) + COALESCE(cache_read, 0) = 0", (since_ms, until_ms)).fetchone()[0]

    # Local routing is a lever the narrative names, so it is counted rather than guessed at. A run counts when every call it made recorded that it stayed on this machine
    # (`core/util/stayed.py`: `events.on_machine`, never the adapter's name, which is the last answering chain member's and says nothing about a re-pointed host or a call
    # nobody recorded) AND no event on its trace billed anything: it only counts as "cost nothing at all" then.
    runs = local_runs = 0
    for run in conn.execute(
            f"SELECT {stayed.COLUMNS}, "
            "COALESCE(SUM(COALESCE(e.cost, 0) > 0 AND COALESCE(e.overhead, 0) = 0), 0) AS billed "
            "FROM runs r LEFT JOIN events e ON e.trace_id = r.trace_id "
            "WHERE r.started_ts >= ? AND r.started_ts <= ? AND COALESCE(r.source, '') <> 'overhead' "
            "GROUP BY r.trace_id", (since_ms, until_ms)):
        runs += 1
        local_runs += stayed.stayed(run) is True and not run["billed"]

    return Ledger(
        window_start_ms=since_ms,
        window_end_ms=until_ms,
        runs=runs,
        model_calls=row["model_calls"],
        tool_calls=row["tool_calls"],
        tokens_in=row["tokens_in"],
        tokens_out=row["tokens_out"],
        cache_read=row["cache_read"],
        cache_write=row["cache_write"],
        cost=row["cost"],
        overhead_calls=row["overhead_calls"],
        overhead_cost=row["overhead_cost"],
        by_model=by_model,
        unanswered_calls=int(unanswered),
        local_runs=local_runs,
    )
