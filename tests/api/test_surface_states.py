"""Four-state violations found by driving every screen, pinned so they cannot come back."""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.api.v1.ledger import _audit_lines

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"


def test_the_audit_page_can_tell_two_hundred_lines_from_two_hundred_of_two_thousand(tmp_path):
    """The gateway's record is capped at 200 lines and the payload does not say so."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    (audit_dir / "gateway-20260812.jsonl").write_text(
        "\n".join(json.dumps({"ts": i, "tool": "Bash", "allowed": i % 2}) for i in range(450)),
        encoding="utf-8")

    payload = _audit_payload(_audit_lines, audit_dir, limit=200)

    assert len(payload["lines"]) == 200, "fixture did not reach the cap; the test is vacuous"
    total = _first_present(payload, ("total", "total_lines", "count", "available"))
    assert total is not None, f'GET /api/v1/audit returned {sorted(payload)} — there is no total'
    assert total == 450, f"the total is present but wrong: {total} for 450 lines on disk"


def test_the_schedule_payload_says_whether_anything_will_actually_fire(tmp_path):
    """Automation prints "NEXT Aug 13, 07:00 AM" on an instance whose scheduler is off."""
    from core.views import reads
    from tests.doubles import fresh_db

    conn = fresh_db(tmp_path / "openassist.db")
    try:
        payload = reads.schedule_dict(conn)
    finally:
        conn.close()

    state = _first_present(payload, ("scheduler", "scheduler_enabled", "daemon",
                                     "scheduler_running", "will_fire", "supervised"))
    assert state is not None, (
        f"GET /api/v1/schedule returned {sorted(payload)} — no field anywhere says whether "
        f"the scheduler is running. The UI renders `next_ms` as 'NEXT Aug 13, 07:00 AM' "
        f"(frontend/src/surfaces/automation/Automation.tsx, the `next` cell) and has nothing to qualify "
        f"it with. The words 'scheduler' and 'daemon' appear zero times in all of "
        f"frontend/src. A dead daemon and a healthy one render identically.")


def test_a_view_that_throws_does_not_take_the_whole_application_down_with_it():
    """One render throw removes the nav rail, every panel and every route."""
    mounts = _boundary_mounts()
    assert mounts, "no <ErrorBoundary> is mounted anywhere — a view throw blanks the page"

    below_the_shell = [path for path in mounts if path.name != "main.tsx"]
    assert below_the_shell, f'the only ErrorBoundary is in {[p.name for p in mounts]}, which wraps the whole app.'


def test_every_client_error_kind_the_beacon_declares_has_something_that_emits_it():
    """Every `ClientError.kind` the beacon declares has something that emits it."""
    declared = _declared_kinds()
    assert "stream" in declared, 'the ClientError union no longer declares a `stream` kind'

    emitted = _emitted_kinds()
    missing = sorted(declared - emitted)
    assert not missing, 'kinds declared in frontend/src/kernel/lib/clientError.ts with nothing that emits them'


def _first_present(payload: dict, keys: tuple[str, ...]):
    """The first of several acceptable spellings, so a fix is not forced into one name."""
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return None


def _audit_payload(reader, audit_dir: Path, *, limit: int) -> dict:
    """Call the audit reader the way the endpoint does, against a directory we control."""
    return reader(audit_dir, limit)


def _tsx_sources() -> list[Path]:
    return [p for p in SRC.rglob("*.ts*") if p.is_file()]


def _boundary_mounts() -> list[Path]:
    """Files that MOUNT an ErrorBoundary — `<ErrorBoundary`, not the import or the class."""
    found = []
    for path in _tsx_sources():
        if path.name == "ErrorBoundary.tsx":
            continue
        if re.search(r"<ErrorBoundary[\s/>]", path.read_text(encoding="utf-8")):
            found.append(path)
    return found


def _declared_kinds() -> set[str]:
    text = (SRC / "kernel" / "lib" / "clientError.ts").read_text(encoding="utf-8")
    match = re.search(r"kind:\s*((?:\"[a-z]+\"\s*\|\s*)+\"[a-z]+\")", text)
    assert match, "could not find the ClientError kind union in kernel/lib/clientError.ts"
    return set(re.findall(r'"([a-z]+)"', match.group(1)))


def _emitted_kinds() -> set[str]:
    """Every literal kind passed to a `report({...})` call anywhere in the client."""
    emitted: set[str] = set()
    for path in _tsx_sources():
        text = path.read_text(encoding="utf-8")
        for call in re.finditer(r"\breport\(\s*\{(.*?)\}\s*\)", text, re.S):
            for kind in re.findall(r'kind:\s*"([a-z]+)"', call.group(1)):
                emitted.add(kind)
    return emitted


def test_the_source_helpers_can_see_what_they_claim_to():
    """The helpers above are regexes over someone else's file, so they get their own check."""
    assert _declared_kinds() >= {"render", "window", "promise"}, 'the kind union did not parse'
    assert _emitted_kinds() >= {"render", "window", "promise"}, 'no report() call sites parsed'
    assert _boundary_mounts(), "the ErrorBoundary mount scan found nothing to reason about"


def test_a_browser_report_records_what_the_server_was_doing(tmp_path, monkeypatch):
    """MEASUREMENT, NOT A RULE, and the rule is the part being refused."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from tests.doubles import fresh_db

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "surface-token")
    db = tmp_path / "openassist.db"
    conn = fresh_db(db)

    client = TestClient(create_app(db))
    reply = client.post("/api/v1/client-errors",
                        # The body CLAIMS to be the owner's Chrome and the header says otherwise.
                        json={"kind": "stream", "message": "live stream dropped",
                              "url": "/app/brains", "user_agent": "Mozilla/5.0 Chrome/141"},
                        headers={"Authorization": "Bearer surface-token",
                                 "User-Agent": "HeadlessChrome/1.0"})
    assert reply.status_code == 200

    row = conn.execute("SELECT uptime_ms, build_hash, user_agent FROM client_errors"
                       ).fetchone()
    assert row["uptime_ms"] is not None and row["uptime_ms"] >= 0, '"during a restart" has to be a number'
    assert row["build_hash"], "a tab open across a promotion runs one bundle against another build's server"
    # No new column for the headless split: the agent has been recorded since 025, and most rows of this
    # table carry a headless one — it is our own driving.
    assert row["user_agent"] == "HeadlessChrome/1.0", 'the agent is read from the request, not from the report'
    conn.close()
