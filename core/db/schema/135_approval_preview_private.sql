-- A private-data card's From, To and What-leaves (docs/specs/park-resume.md, "The private-data card").
--
-- The guard spools, beside the action it renders, the structured match (class, source, would, masked: never the value), a line per thing that
-- leaves, the labels of what the session read, and the host the call goes to, and its preview tag covers all four (`policy.PreviewMAC`,
-- preview-v2). This column holds them as one JSON text, `{"match": {...}, "leaves": [...], "sources": [...], "host": "..."}`, so a column the room
-- rewrites changes what `card_view` recomputes and the card can only be denied.
--
-- NULLABLE: every other card has none. A preview folded before this migration carries a v1 tag that verifies nowhere (the tag version changed with
-- the column), and it is not backfilled.
ALTER TABLE approval_previews ADD COLUMN private TEXT;
