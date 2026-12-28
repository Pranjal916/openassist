-- WHEN THE CLOCK'S LOOP LAST CAME ROUND, apart from when it last beat. `beat_ms` is written by every beat, and those between a tick's occurrences keep the clock's
-- self-watch from reading a long job as a stopped loop; they are not the moment an occurrence's lateness is measured from. A process that died after a long job and
-- woke on `beat_ms` judged an occurrence that came due during the job on its grace alone, and skipped it. `anchor_ms` is written only by the beat at the top of the
-- loop, so a restart reads the last time the loop came round. NULL on a row written before this column: it reads as `beat_ms`, which is what it was.
ALTER TABLE scheduler_pulse ADD COLUMN anchor_ms INTEGER;
