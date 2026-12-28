-- Which tool a `memory_access` row is (`kind` stays the five words 115 checks, and four tools
-- write) and, for a digest or a search, the note paths it handed over as a JSON array.
ALTER TABLE memory_access ADD COLUMN tool TEXT NOT NULL DEFAULT '';
ALTER TABLE memory_access ADD COLUMN paths TEXT NOT NULL DEFAULT '';
UPDATE memory_access SET tool = CASE kind WHEN 'digest' THEN 'digest' ELSE 'memory_' || kind END;
