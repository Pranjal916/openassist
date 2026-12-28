-- Migration 002: the control plane in front of the loop.
--
-- `events` is FROZEN and untouched here. What this migration adds is trace-level: a run now has
-- a raw prompt (what you actually said), a compiled spec (what the Intent Compiler
-- understood), and a routing decision with the rules that produced it. None of that
-- belongs in an event row — events are per-call, these are per-run.
--
-- Storing the route as JSON rather than as columns is deliberate: routing policy is
-- the part of this system most likely to change every week (DESIGN.md's routing-and-tiering
-- section starts with rules and explicitly leaves the door open to an LLM router later).
-- Pinning today's rule set
-- into the schema would mean a migration per policy tweak.

ALTER TABLE runs ADD COLUMN raw_prompt    TEXT;     -- pre-compilation input (the compiler's rule: never lose it)
ALTER TABLE runs ADD COLUMN compiled_spec TEXT;     -- TaskSpec as JSON
ALTER TABLE runs ADD COLUMN route         TEXT;     -- Route as JSON, incl. rules_fired
ALTER TABLE runs ADD COLUMN model         TEXT;     -- concrete model the router chose
ALTER TABLE runs ADD COLUMN compiler_ms   INTEGER;  -- what normalization cost in wall-clock

-- The trace tree walks parent -> children; without this it is a full scan per node.
CREATE INDEX IF NOT EXISTS idx_events_parent ON events(parent_id);
CREATE INDEX IF NOT EXISTS idx_runs_ns       ON runs(ns);
