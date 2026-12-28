-- The checklist, as a table rather than as prose in a document.
--
-- The 07:00 briefing already scans the brain for `- [ ]` markers and prints them. That is
-- a READ of somebody else's file: you cannot tick one, and tomorrow's briefing prints it
-- again whether or not you did it. The need is interactive — a daily brief with
-- todos and an interactive checklist — and interactive means
-- there has to be somewhere to put the tick.
--
-- WHY A TABLE AND NOT A NOTE. A todo is not a durable fact about your life; it is a piece
-- of state with two values that stops mattering once it flips. Writing one into a brain
-- would put 365 near-identical rows a year into the corpus every retrieval reads, which is
-- exactly the store pollution the write rules exist to prevent (DESIGN.md's write-rules
-- section) and the same
-- argument that keeps briefings out of `data/brains/`.
--
-- `source`      where it came from: 'brief' (proposed by the 07:00 job, deterministically
--               — see core/todos.propose), 'chat' (you kept something a turn produced) or
--               'user' (you typed it). Kept because a proposal you never ticked and a task
--               you wrote down are different signals about the same day, and the curation
--               job needs to tell them apart to know whether its proposals are any
--               good.
-- `ns`          the namespace this belongs to, when it belongs to one. NAMESPACES ARE
--               WALLS: a todo carrying a `finance` item must be filterable out of a screen
--               that is not allowed to show finance, so the wall has to be on the row.
-- `session_id` / `trace_id`
--               provenance for a todo that came out of a conversation or a run, so "why is
--               this on my list" is a link rather than a memory.
-- `briefing_day`
--               which morning proposed it. This is what stops the 07:00 job proposing the
--               same item every day forever: it can see it already did.
--
-- events stays at exactly 20 columns. Nothing here touches it.

CREATE TABLE IF NOT EXISTS todos (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  text          TEXT    NOT NULL,
  source        TEXT    NOT NULL DEFAULT 'user',
  ns            TEXT,
  created_ms    INTEGER NOT NULL,
  done_ms       INTEGER,
  session_id    TEXT,
  trace_id      TEXT,
  briefing_day  TEXT
);

-- The only hot query is "what is still open", and the whole point of a checklist is that
-- the open set stays small while history grows without bound. Partial, for the same reason
-- as idx_operations_open: bounded by what is outstanding, not by everything ever written.
CREATE INDEX IF NOT EXISTS idx_todos_open ON todos(created_ms DESC) WHERE done_ms IS NULL;

-- The 07:00 job's dedupe question — "did I already propose this today?" — is asked once a
-- morning against a day string, which is cheap enough to matter only because the table is
-- also scanned by the curation pass.
CREATE INDEX IF NOT EXISTS idx_todos_briefing_day ON todos(briefing_day)
  WHERE briefing_day IS NOT NULL;
