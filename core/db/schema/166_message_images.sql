-- THE IMAGES THE OWNER SENT WITH A MESSAGE, as their bytes (`core/sessions/images.py`).
--
-- Owner: the door writes them with the question (`POST /sessions/{id}/chat`, type and size checked there); the loop reads them when it
-- calls a model that takes images, and the thread serves them back as thumbnails. Retention: the message's, as its text: deleted with
-- its conversation (`sessions.delete`) and with a question taken back (`thread.retract`), explicitly; the cascades are the backstop.
-- Footprint: at most `MAX_PER_MESSAGE` images of `IMAGE_BYTES_MAX` each per message the owner sends with images.
CREATE TABLE IF NOT EXISTS message_images (
  id         INTEGER PRIMARY KEY,
  message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  media_type TEXT NOT NULL CHECK (media_type IN ('image/png', 'image/jpeg', 'image/gif', 'image/webp')),
  data       BLOB NOT NULL,
  created_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_message_images_message ON message_images (message_id);
CREATE INDEX IF NOT EXISTS idx_message_images_session ON message_images (session_id);
