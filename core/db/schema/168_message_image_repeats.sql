-- AN IMAGE SENT AGAIN IN THE SAME CHAT IS A REPEAT, NOT A SECOND COPY (`core/sessions/images.keep`).
--
-- `same_as`: the id of the row in this chat that holds the bytes; the repeat's own `data` is empty. Set when an edit, a regenerate
-- or a new message carries bytes this chat already holds. Readers take the bytes from that row (`images._ROWS`). Taking back the
-- question that holds them hands them to its first repeat (`images.forget`); deleting the chat deletes every row. A fork copies the
-- bytes into the new chat. Not a declared foreign key, so a delete never fails on a repeat; `images.forget` keeps it whole.
ALTER TABLE message_images ADD COLUMN same_as INTEGER;
CREATE INDEX IF NOT EXISTS idx_message_images_same_as ON message_images (same_as) WHERE same_as IS NOT NULL;
