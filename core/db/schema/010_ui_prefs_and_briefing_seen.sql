-- 010_ui_prefs_and_briefing_seen.sql — the daily-driver additions.
--
-- Two additions, both about the product being USED rather than being built.
--
-- `ui_prefs` makes the owner's dashboard arrangement server-side data rather than
-- localStorage. That is a deliberate architecture choice, not a storage convenience: the
-- layout belongs to the person, not to a browser profile, so a phone over Tailscale or a
-- future replacement front-end inherits it through the same /api/v1 the current UI uses.
-- It is also the mechanism behind "customizable dashboards" — panels are data.
--
-- `briefing_seen` is the receipt that makes a daily-use metric possible at all. The 07:00
-- briefing has existed and nothing has ever recorded whether a human read it, so
-- "is this a daily driver?" has been unanswerable. A read-rate needs a read event.
--
-- events stays at exactly 20 columns. Nothing here touches it.

CREATE TABLE IF NOT EXISTS ui_prefs (
  key         TEXT PRIMARY KEY,
  json        TEXT NOT NULL,
  updated_ms  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS briefing_seen (
  -- The briefing's own day, not the time it was opened: reading Tuesday's briefing on
  -- Wednesday is still reading Tuesday's briefing, and the read-rate should say so.
  briefing_day TEXT PRIMARY KEY,
  seen_ms      INTEGER NOT NULL,
  -- Which surface it was read on. If the answer turns out to be "always the CLI", the
  -- mission-control briefing view failed and the metric should be able to show that.
  surface      TEXT NOT NULL DEFAULT 'app'
);
