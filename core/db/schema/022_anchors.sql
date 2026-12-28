-- The anchor counts were computed and thrown away.
--
-- `Rubric.anchors` was added earlier — deterministic facts an answer must contain, checked
-- before the judge and capping the score when missed — and `ArmResult` carries
-- `anchors_found` / `anchors_missed`. `_persist` never wrote them. So the one real
-- smartness run knows that `offer-navigation` was capped, and cannot say by how much or on
-- which facts: the counts lived only in the process that computed them, and the sentence
-- naming the missed facts was overwritten by the SHAPED branch before it reached the row.
--
-- These are the deterministic half of the smartness measurement — the half that does not
-- depend on a 7B judge's opinion — which makes them the last thing that should have been
-- ephemeral. A bench number whose supporting evidence cannot be re-read is a bench number
-- you have to take on trust.
--
-- Nullable with no default on purpose: NULL means "this row predates the columns", which is
-- true of every row written before now and must stay distinguishable from a real 0. Reading
-- 0 for a row written before these columns existed would claim the answer found no facts, which is not what happened —
-- nobody looked.
ALTER TABLE bench_results ADD COLUMN anchors_found INTEGER;
ALTER TABLE bench_results ADD COLUMN anchors_missed INTEGER;
