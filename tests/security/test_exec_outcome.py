"""`core.security.exec_outcome.report_exec_outcome`: best-effort, and never raises — but a report
the gateway drops must still be visible somewhere, since nothing else surfaces it.
"""

from __future__ import annotations

import logging
import urllib.error

from core.security import exec_outcome as exec_outcome_mod


def test_a_gateway_4xx_is_logged_at_warning_not_debug(monkeypatch, caplog):
    """A 4xx from /exec/outcome (a malformed report `validateExecOutcome` refused, or any other non-2xx) must land at warning, not debug."""
    def _raise(*_a, **_k):
        raise urllib.error.HTTPError(
            "http://gateway.invalid/exec/outcome", 400, "Bad Request", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", _raise)

    with caplog.at_level(logging.WARNING, logger="core.security.exec_outcome"):
        exec_outcome_mod.report_exec_outcome(
            trace_id="t1", span_id="s1", status="refused", reason="no_ticket")

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings, "a report the gateway answered 4xx left no WARNING-level log line"
    assert "t1" in warnings[0].getMessage() and "s1" in warnings[0].getMessage()


def test_nothing_logs_below_warning_for_the_same_failure(monkeypatch, caplog):
    """A fixture must not supply the answer: this confirms the failure path does not also log at debug/info first and warning second."""
    def _raise(*_a, **_k):
        raise urllib.error.HTTPError(
            "http://gateway.invalid/exec/outcome", 400, "Bad Request", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", _raise)

    with caplog.at_level(logging.DEBUG, logger="core.security.exec_outcome"):
        exec_outcome_mod.report_exec_outcome(
            trace_id="t1", span_id="s1", status="refused", reason="no_ticket")

    levels = {r.levelno for r in caplog.records}
    assert levels == {logging.WARNING}, f"logged at {levels}, want only WARNING"
