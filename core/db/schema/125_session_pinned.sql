-- A conversation the owner pinned: when, as epoch milliseconds, or NULL for one that is not.
--
-- The Chats pane draws pinned conversations first, in their own group, and `PATCH /sessions/{id}` with `{"pinned": true|false}` is the only
-- writer. Pinning is a write about the conversation rather than one inside it, so `sessions.updated_ms` does not move: a pinned chat keeps its
-- place by date within the group, and pinning an old one does not make it look recently spoken in.
ALTER TABLE sessions ADD COLUMN pinned_at INTEGER;
