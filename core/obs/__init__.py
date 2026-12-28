"""Observability that stays ours: the names the world uses, the columns nobody else has.

`genai.py` maps event rows onto the OpenTelemetry GenAI vocabulary, so `otlp.py` is an exporter, not a
re-instrumentation; `log.py` gives a log line the trace it belongs to. No dependency is added: this package
lives in the process that holds the credential boundary. It only maps and stamps what `core.runs` and
`core.db` hold.
"""

__all__ = ["api_store", "genai", "log", "otlp"]
