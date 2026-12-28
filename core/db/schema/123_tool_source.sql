-- The number a tool result was handed to the model under, kept beside what the call said.
--
-- `[Source n]` opens each tool result that worked (`core/agent/citations.py`), and an answer cites it as `[n]`. The number is
-- written HERE, when the row is written, and never counted again from `events`: `core/security/audit` rewrites `events.allowed`
-- and `status` for every row under a span, and a local server reuses `call_0` across replies, so a recount of "allowed and ok"
-- drifts after the fold and a chip would open another call's result. NULL on every call that was refused, held, challenged or
-- failed, on every other tool call, and on every row written before this migration, none of which was numbered. The row is kept
-- for a result that said nothing, as 122 keeps it for a call's hosts. On this side table rather than `events` for 085's reason.
-- Read back by `core/reads/citations.py`, which serves `GET /runs/{id}/sources`.

ALTER TABLE tool_outputs ADD COLUMN source INTEGER;
