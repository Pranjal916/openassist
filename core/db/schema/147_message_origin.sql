-- Where the words in a conversation came from. A thread row carries the origin the console stored for it, `{kind, source, receipt, trace, seq}` as JSON: the receipt is the sentinel's MAC over
-- the row's place and text (`gateway/internal/provenance`), minted when the console wrote the row. NULL is no receipt, which reads as outside text: unsigned means outside, and nothing about
-- a row's age or place is trusted that the MAC does not seal. Only a row the console wrote of the owner's own words, a steered message or a background task's report carries one; the rows
-- that predate this were vouched for once, at the console's first start after it (`core.security.provenance.backfill`).
ALTER TABLE messages ADD COLUMN origin TEXT;

-- A message in a run's inbox names the thread row it came from, and a row of it is one message of that run once: the inbox is a table the agent can write, and a genuine message
-- written into it twice would restart the run's budgets twice. (A row that repeats another's message is dropped first and the oldest kept, which no real run has.)
DELETE FROM run_inbox WHERE message_id IS NOT NULL AND id NOT IN (SELECT MIN(id) FROM run_inbox WHERE message_id IS NOT NULL GROUP BY trace_id, message_id);
CREATE UNIQUE INDEX IF NOT EXISTS run_inbox_one_per_message ON run_inbox (trace_id, message_id) WHERE message_id IS NOT NULL;
