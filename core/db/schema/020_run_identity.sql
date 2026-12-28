-- 020_run_identity.sql: whose credential answered this run.
--
-- One instance can be served by more than one account over its life — a
-- different account signed in later — and it needs to know its OWN usage
-- rather than everything the machine happened to spend. The CLI has said whose credential
-- served every run since early in the build — `apiKeySource` on the system/init record —
-- and the runner captured it into an attribute nothing ever persisted (the same shape as
-- an earlier session_id bug: "captured" was true only of memory).
--
-- One column on runs. Rows written before this migration are NULL and stay NULL —
-- including any run served earlier by a different account, which is exactly the case
-- that motivated the column. That history is honestly unattributable: nothing recorded
-- the fact at the time, and backfilling a guess would be inventing evidence. The
-- manual states this limit in docs/manual/the-numbers.md.
--
-- events stays at exactly 20 columns. Nothing here touches it.

ALTER TABLE runs ADD COLUMN api_key_source TEXT;
