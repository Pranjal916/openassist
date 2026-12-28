# core.obs

Observability that stays ours: the names the world uses, the columns nobody else has. Maps
and stamps what `core.runs` and `core.db` already hold; owns neither.

- `genai.py` — maps our event rows onto the OpenTelemetry GenAI vocabulary
- `otlp.py` — the same rows as an OTLP/JSON export body (allowlisted fields, ids from `events.id`)
- `log.py` — gives a log line a timestamp and the trace it belongs to

**Tests:** `tests/obs/test_obs.py`, `tests/db/test_otlp_mirror.py`, `tests/security/test_metered.py`.

**Longer narrative:** none dedicated.
