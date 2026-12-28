-- Everything that thinks writes a row -- and the ledger stops counting our thinking as your work.
--
-- Sixteen call sites reached a model client's `chat()` directly and produced no `events` row:
-- the judge, the critic, the presenter, compaction, distill, categorise, hygiene, the
-- vocabulary audit, the cold-user pass, sessions, the intent compiler, eval promotion and
-- three CLI commands. `core/models_probe.py` named this hole in its own docstring and refused
-- to copy it -- "unmetered work in a project whose headline claim is a ledger of all work"
-- Metering them is half a fix. The other half is this column, and without it the fix
-- would have been a regression wearing a completeness argument.
--
-- WHY COMPLETENESS ALONE WOULD HAVE MADE THE HEADLINE NUMBER WORSE. `core/ledger.py` computes
-- `value_delivered` as SUM(baseline_cost) over every event in the window, and `event_for`
-- prices a local call at zero paid and a real market baseline -- which is correct, and is the
-- whole point of routing work to a free model. But the judge scoring an eval answer is not
-- work the owner would otherwise have bought at market. It is what this control plane spends
-- to run itself. Folding it into `value_delivered` would have raised the efficiency multiplier
-- by exactly the amount of our own overhead, and an error that runs in the direction that
-- flatters us is the one to be least generous about (`core/cost/metering.py` argues this about
-- a stale price; it is the same argument about a wrong denominator).
--
-- So one nullable flag, read by the ledger's two sums. `overhead = 1` means the control plane
-- was thinking about its own work; NULL or 0 means the run's work, which is the owner's. Both
-- are reported. Overhead is now VISIBLE rather than counted -- today it is neither, which is
-- strictly the worst of the three states, because a number nobody can see cannot be argued
-- with and cannot be reduced.
--
-- NULLABLE, and for the same load-bearing reason as 050. Every row already in this database
-- was written by an adapter turn on a real run, so absent means "the owner's work" and the
-- historical ledger is unchanged to the cent. A NOT NULL DEFAULT 0 would have said the same
-- thing more loudly and cost a table rewrite on every instance; the difference is that a
-- reader of this file has to be told which way the default falls, so: absent = the owner's.
ALTER TABLE events ADD COLUMN overhead INTEGER;

-- WHICH part of the machinery, because "visible so it can be reduced" is a claim that needs a
-- breakdown to be actable on. One flat number for overhead tells the owner it exists; `purpose`
-- tells the owner it is the judge, and the judge is a thing with a model choice and a token budget.
-- Values come from `core.metered.PURPOSES`, which is a closed set for exactly one reason: a
-- typo'd free-form label produces a row that looks fine and groups with nothing.
ALTER TABLE events ADD COLUMN purpose TEXT;

CREATE INDEX IF NOT EXISTS idx_events_overhead ON events(overhead) WHERE overhead = 1;

-- Which build produced a bench score rides along here too, because it is one ALTER and it
-- unblocks every cross-release trend row.
--
-- A bench run records what scored what, and nothing about the tree that produced it, so two
-- runs a week apart cannot be compared: the only ordering available is `ts`, and a timestamp
-- says when the measurement happened rather than what was measured. Stamped from `buildinfo`
-- -- `core/version.py:version()`, a tag when pinned and a `git describe` otherwise -- never
-- from a timestamp, which is the register's own wording and the reason it is the stated
-- prerequisite for the cross-release trend.
--
-- `version` is the human handle and `build_hash` is the one that cannot lie: a tag can be
-- moved and a dirty worktree describes as its last tag plus `-dirty`, while the UI fingerprint
-- is content. Two columns because they answer different questions -- "which release" and "was
-- it really that release".
ALTER TABLE bench_runs ADD COLUMN version    TEXT;
ALTER TABLE bench_runs ADD COLUMN build_hash TEXT;
