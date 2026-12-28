-- The plugin tools a run's turn was offered, by wire name (`mcp__<plugin>__<tool>`), as a JSON array: what `GET /tools?trace=` answers a screen that asks whether a name a reply wrote out
-- was a tool the turn could have called. Without it the answer was the plugins installed NOW, so one added after the turn read as a call that failed and one removed since as an answer.
--
-- Owner: the loop, one write as each leg begins (`core/runs/offered.record`), from the attach whose tools it sends the model, before a run that holds its plugins back narrows its list
-- (held-back tools stay callable by name). The latest leg wins: a leg resumed after a card is offered what is installed when it resumes. Reader: `core/runs/offered.of_run`.
-- NULL is "no list stored" (a run from before this column, or one whose leg has not begun) and the reader answers the installed set as a named fallback; `[]` is a turn offered no plugin.
-- Retention: with the run row (`core/jobs/log_prune`). Footprint: a few dozen names of about forty characters, a few KB a run.
ALTER TABLE runs ADD COLUMN offered_plugin_tools TEXT;
