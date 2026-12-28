-- WHERE A MODEL CALL RAN, as the admission gate measured it when the client was built (`admission.on_machine_here`: a loopback host, or the exact host and
-- port an on-machine catalog row ships with), not as its provider slug reads. `ollama-local` can be re-pointed through its approval card at another host, and
-- `custom` at a loopback server; a receipt that read the slug said Stayed over the first and Left over the second.
--
-- 1 the call stayed on this machine, 0 it did not, NULL nobody recorded it: every row written before this migration, and a row with no client behind it (a
-- turn that ended before another call). The receipt never reads NULL as Stayed. It is not backfilled.
ALTER TABLE events ADD COLUMN on_machine INTEGER;
