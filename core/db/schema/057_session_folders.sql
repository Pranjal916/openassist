-- Folders over conversations.
--
-- WHAT WAS ACTUALLY MISSING, confirmed three ways before this was written: nothing in
-- `sessions` grouped sessions, `GET /sessions` took only limit/archived/spoken_in/keep/q/
-- overhead, and the only grouping the rail had was time — today, yesterday, earlier, which
-- is a fact about a conversation rather than a decision about one. The two nearest existing
-- concepts are both the wrong shape: `ns` is a routing and policy boundary the gateway
-- enforces (a brain is not a folder — `core/memory/warrant.py` says so at length), and
-- `archived` is a boolean, not a container.
--
-- A TABLE RATHER THAN A COLUMN OF NAMES, and the difference is one case: an EMPTY folder.
-- `sessions.folder TEXT` would make a folder a property of its members, so a folder you
-- just made would not exist until you put something in it — you would name it, watch it
-- vanish, and file the bug. It also makes renaming a folder an UPDATE over every row that
-- happens to hold the old string, which is a rename that can half-succeed.
--
-- NAMES ARE UNIQUE, CASE-INSENSITIVELY. Two folders called `Work` and `work` are two
-- places a person believes is one place, and the conversation they cannot find is in the
-- other one. `COLLATE NOCASE` on the index rather than on the column so the stored name
-- keeps the capitalisation the owner typed and only the comparison ignores it.
--
-- ON DELETE SET NULL is the backstop and not the mechanism: `core/shell/sessions.py`
-- unfiles a folder's conversations explicitly before removing it, because a foreign-key
-- action only fires when `PRAGMA foreign_keys` is on and a conversation must never depend
-- on a pragma to survive its folder. Deleting a folder deletes NOTHING else, ever.

CREATE TABLE IF NOT EXISTS folders (
  id         INTEGER PRIMARY KEY,
  name       TEXT    NOT NULL,
  created_ms INTEGER NOT NULL,
  -- Moves when the folder is renamed AND when something is filed into or out of it, which
  -- is what lets the live stream's `sessions` revision notice a move. `sessions.updated_ms`
  -- deliberately does NOT move for a filing: when a conversation was last spoken in is not
  -- changed by where it was put, and using it here would reorder the whole list on a move.
  updated_ms INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_folders_name ON folders(name COLLATE NOCASE);

ALTER TABLE sessions ADD COLUMN folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL;

-- The list asks for one folder's conversations at a time, and asks for the unfiled ones the
-- same way. Both are this index.
CREATE INDEX IF NOT EXISTS idx_sessions_folder ON sessions(folder_id);
