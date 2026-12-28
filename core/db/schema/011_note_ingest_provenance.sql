-- 011_note_ingest_provenance.sql — Mission Control: the ingest path stops being theater.
--
-- Onboarding already existed and had never ingested a note. It scans, it renders
-- a consent manifest, it raises a namespace-mapping proposal — and `Learned.ingested` has
-- defaulted to False for its whole life, because there was nothing to set it True. This
-- migration is what a real ingest needs, and it is deliberately two columns.
--
-- `origin` answers "where did this row come from?", and it exists because of a hazard
-- that would otherwise destroy the owner's ingested brain silently. `index.reindex()`
-- rebuilds the index from `data/brains/**` and DELETES any row whose file it cannot find
-- there — correct when every note is a file under that root, and catastrophic the moment
-- rows arrive from a vault somewhere else. The first reindex after the first ingest would
-- have dropped every note and reported it as routine cleanup. With
-- `origin`, reindex scopes itself to what it actually manages and ingested rows survive.
--
-- `tags` is the smaller story: `store._tags_of` has long parsed frontmatter tags and
-- thrown them away at the database boundary, so the curator could see them in-process and
-- nothing could ever query them. A notes folder is usually tagged; retrieval that ignores tags is
-- ignoring the owner's own filing system.
--
-- What this migration deliberately does NOT add: a `note_links` table. Wikilinks and
-- backlinks are the obvious next step and a graph view is the obvious feature, but no
-- link extraction exists anywhere in the codebase yet, and inventing a schema for edges
-- before anything produces one is how you get a table that is always empty. Edges start
-- from co-retrieval (`runs.memory_used` already records which notes a run was handed) if
-- and when they earn a migration of their own.
--
-- events stays at exactly 20 columns. Nothing here touches it.

ALTER TABLE notes ADD COLUMN origin TEXT NOT NULL DEFAULT 'store';

ALTER TABLE notes ADD COLUMN tags TEXT;

-- reindex() and the ingest both filter on (ns, origin); every existing row is 'store' by
-- the default above, so the index serves the same query shape as before this migration,
-- unchanged.
CREATE INDEX IF NOT EXISTS idx_notes_ns_origin ON notes(ns, origin);
