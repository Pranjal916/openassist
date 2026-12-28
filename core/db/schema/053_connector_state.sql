-- Where a connector's sync got to, and what happened last time it tried.
--
-- ONE ROW PER CONNECTOR, and the cursor is OPAQUE. ADR-007's first decision makes the seam
-- `list_changes(cursor)` with a provider-owned cursor: Gmail's is a `historyId`, a
-- calendar's is a `syncToken`, and a future one might be a timestamp. Nothing outside the
-- provider may parse it, which is why this column is TEXT and not an integer — an integer
-- would invite arithmetic on somebody else's identifier, and the first `cursor + 1` would
-- silently skip a message.
--
-- WHY NOT IN THE KEYCHAIN BESIDE THE TOKEN. A cursor is not a secret and it belongs to the
-- database that holds the notes it produced, so a restored database and its sync position
-- travel together. Splitting them would let a restored backup re-sync from a position that
-- describes messages the notes table no longer has.
--
-- `last_error` IS A PRODUCT SURFACE, NOT A LOG LINE. A connector that has been failing for
-- three days looks exactly like a connector with nothing new to fetch: both produce no
-- notes and say nothing. The screen has to be able to tell the owner which one they have, and
-- it cannot ask hostd — a fetch that failed left no trace there either. So the last failure
-- is kept where the surface reading it already looks, and it is CLEARED on the next success
-- rather than accumulating: the question is "is it working now", not "what has ever gone
-- wrong", and the second question is what the event ledger is for.

CREATE TABLE IF NOT EXISTS connector_state (
  slug          TEXT PRIMARY KEY,
  cursor        TEXT,
  last_sync_ms  INTEGER,
  last_error    TEXT,
  notes_written INTEGER NOT NULL DEFAULT 0
);
