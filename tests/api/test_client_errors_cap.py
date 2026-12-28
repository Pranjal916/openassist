"""`POST /api/v1/client-errors` is capped per session and the table keeps a bounded history."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import ops as ops_mod
from core.api.v1.client_errors import limits, window_of
from core.db import migrate as migrations
from core.security import account as account_mod
from core.security import rails
from core.views.surfaces import ui as ui_mod
from tests.doubles import fresh_db

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = json.loads((ROOT / "config" / "policy.json").read_text())
KEYS = ("client_errors_per_window_max", "client_errors_window_secs",
        "client_errors_rows_max", "client_errors_days_max")
TOKEN = "client-errors-cap-bearer"
URL = "/api/v1/client-errors"
T0 = 1_790_000_000_000
SECOND = 1000
DAY = 86_400_000


class Clock:
    """The route's `now_ms`, held still until the test moves it."""

    def __init__(self) -> None:
        self.ms = T0

    def __call__(self) -> int:
        return self.ms

    def advance(self, ms: int) -> None:
        self.ms += ms


def _policy(tmp_path, monkeypatch, **security) -> None:
    doc = json.loads(json.dumps(SHIPPED))
    doc["security"].update(security)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "no-overlay.json"))
    rails.forget()


@pytest.fixture()
def clock(monkeypatch):
    held = Clock()
    monkeypatch.setattr(ops_mod, "now_ms", held)
    return held


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    yield path
    rails.forget()


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


def _report(client, label, **headers):
    return client.post(URL, json={"kind": "window", "message": label}, headers=headers)


def _browser(app, key) -> TestClient:
    """A signed-in session of its own: a fresh cookie, and the Origin a cookie-proved POST needs."""
    made = TestClient(app, headers={"Origin": "http://testserver", "Authorization": ""})
    made.cookies.set(ui_mod.SESSION_COOKIE, ui_mod.mint_session(key))
    return made


def _kept(db) -> list[str]:
    conn = migrations.connect(db)
    try:
        return [r["message"] for r in conn.execute(
            "SELECT message FROM client_errors ORDER BY id")]
    finally:
        conn.close()


def _labels(start: int, stop: int) -> list[str]:
    return [f"boom {n}" for n in range(start, stop)]


def test_the_shipped_numbers_are_the_issues():
    assert [SHIPPED["security"][k] for k in KEYS] == [20, 60, 10_000, 30]


def test_the_21st_report_in_a_minute_is_refused_and_stored_nowhere(client, db, clock):
    for n in range(20):
        assert _report(client, f"boom {n}").status_code == 200
        clock.advance(SECOND)                    # twenty seconds in all: one window
    refused = _report(client, "boom 20")

    assert refused.status_code == 429, refused.text
    body = refused.json()
    assert body["error"] == "rate_limited" and body["detail"], body
    assert int(refused.headers["retry-after"]) >= 1
    assert _kept(db) == _labels(0, 20), "a refused report must leave no row behind"


def test_a_new_window_accepts_again(client, db, clock):
    for n in range(20):
        assert _report(client, f"boom {n}").status_code == 200
    assert _report(client, "boom 20").status_code == 429

    clock.advance(59 * SECOND)
    assert _report(client, "boom 20").status_code == 429, "still inside the minute"

    clock.advance(2 * SECOND)
    for n in range(20, 40):
        assert _report(client, f"boom {n}").status_code == 200, "the full cap is back"
    assert _report(client, "boom 40").status_code == 429, "and it is a cap again, not a pass"
    assert _kept(db) == _labels(0, 40)


def test_the_cap_and_the_window_are_the_policys(client, db, clock, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, client_errors_per_window_max=2, client_errors_window_secs=10)
    assert [_report(client, f"boom {n}").status_code for n in range(3)] == [200, 200, 429]
    clock.advance(11 * SECOND)
    assert _report(client, "boom 3").status_code == 200
    assert _kept(db) == ["boom 0", "boom 1", "boom 3"]


@pytest.mark.anonymous
def test_a_session_is_counted_apart_from_other_sessions_and_from_the_bearer(
        db, clock, tmp_path, monkeypatch):
    """Each signed-in session has its own count; a bearer caller is counted by address."""
    _policy(tmp_path, monkeypatch, client_errors_per_window_max=3)
    account_mod.forget_the_cached_salt()
    key = account_mod.session_key(TOKEN)

    app = create_app(db)

    first, second = _browser(app, key), _browser(app, key)
    assert [_report(first, f"a{n}").status_code for n in range(4)] == [200, 200, 200, 429]
    assert _report(second, "b0").status_code == 200, "another session starts from none"
    scripted = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    assert _report(scripted, "c0").status_code == 200, "so does a caller with the bearer"
    assert _kept(db) == ["a0", "a1", "a2", "b0", "c0"]


@pytest.mark.anonymous
def test_a_made_up_cookie_does_not_buy_a_fresh_count(db, clock, tmp_path, monkeypatch):
    """The count follows the credential that proved the request, never a cookie it carries."""
    _policy(tmp_path, monkeypatch, client_errors_per_window_max=3)
    account_mod.forget_the_cached_salt()
    real = ui_mod.mint_session(account_mod.session_key(TOKEN))
    origin = "http://testserver:8000"           # a port, so the instance cookie name is read too
    app = create_app(db)

    with_bearer = TestClient(app, base_url=origin,
                             headers={"Authorization": f"Bearer {TOKEN}", "Origin": origin})
    codes = []
    for n in range(4):
        with_bearer.cookies.set(ui_mod.SESSION_COOKIE, f"made{n}.9999999999.up")
        codes.append(_report(with_bearer, f"x{n}").status_code)
    assert codes == [200, 200, 200, 429], "a bearer caller is one count whatever cookies it sends"

    browser = TestClient(app, base_url=origin,
                         headers={"Authorization": "", "Origin": origin})
    browser.cookies.set(ui_mod.SESSION_COOKIE, real)
    codes = []
    for n in range(4):
        browser.cookies.set(ui_mod.session_cookie_name(8000), f"junk{n}.9999999999.up")
        codes.append(_report(browser, f"y{n}").status_code)
    assert codes == [200, 200, 200, 429], "a junk cookie beside the real one is the same session"


@pytest.mark.anonymous
def test_idle_reporters_are_swept_so_the_count_stays_bounded(db, clock):
    """The map holds the reporters active in one window, not every one ever seen."""
    account_mod.forget_the_cached_salt()
    key = account_mod.session_key(TOKEN)
    app = create_app(db)

    for n in range(5):
        assert _report(_browser(app, key), f"s{n}").status_code == 200
    assert len(window_of(app)) == 5, "control: five sessions are held while they are inside it"

    clock.advance(61 * SECOND)
    scripted = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    assert _report(scripted, "late").status_code == 200
    assert len(window_of(app)) == 1, "the five idle sessions are gone; only the caller is held"


def test_pruning_keeps_the_newest_rows_and_never_more_than_the_bound(
        client, db, clock, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, client_errors_rows_max=5)
    for n in range(8):
        assert _report(client, f"boom {n}").status_code == 200
        assert len(_kept(db)) <= 5, f"after report {n}"
        clock.advance(SECOND)
    assert _kept(db) == _labels(3, 8)


def test_rows_older_than_the_days_are_removed_and_younger_ones_stay(
        client, db, clock, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, client_errors_days_max=2)
    assert _report(client, "A").status_code == 200
    clock.advance(DAY)
    assert _report(client, "B").status_code == 200
    assert _kept(db) == ["A", "B"], "a day-old row is inside two days"

    clock.advance(DAY + DAY // 2)                # A is now 2.5 days old, B 1.5
    assert _report(client, "C").status_code == 200
    assert _kept(db) == ["B", "C"]


def test_a_refused_report_prunes_nothing_and_stores_nothing(
        client, db, clock, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, client_errors_per_window_max=1, client_errors_rows_max=1)
    assert _report(client, "kept").status_code == 200
    clock.advance(SECOND)
    assert _report(client, "refused").status_code == 429
    assert _kept(db) == ["kept"]


def _import_under(policy: Path, overlay: Path) -> subprocess.CompletedProcess:
    """A fresh interpreter importing the module under `policy`: the start, not the first report."""
    return subprocess.run([sys.executable, "-c", "import core.api.v1.client_errors"],
                          cwd=ROOT, text=True, capture_output=True, timeout=120,
                          env={**os.environ, "OPENASSIST_POLICY_PATH": str(policy),
                               "OPENASSIST_POLICY_OVERLAY": str(overlay)})


def test_the_four_numbers_are_read_off_one_copy_of_the_policy(monkeypatch):
    """Each `effective()` reads both files and copies the document; a report pays for one."""
    real, calls = rails.effective, []
    monkeypatch.setattr(rails, "effective", lambda: calls.append(1) or real())
    assert limits().per_window == 20
    assert len(calls) == 1


def test_the_shipped_policy_imports_clean(tmp_path):
    """The control for the refusals below, run once."""
    assert _import_under(ROOT / "config" / "policy.json", tmp_path / "no-overlay.json"
                         ).returncode == 0


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("bad", ["missing", 0])
def test_a_policy_without_a_number_refuses_at_import_naming_its_key(tmp_path, key, bad):
    doc = json.loads(json.dumps(SHIPPED))
    if bad == "missing":
        doc["security"].pop(key)
    else:
        doc["security"][key] = bad
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))

    refused = _import_under(path, tmp_path / "no-overlay.json")
    assert refused.returncode != 0 and f"security.{key}" in refused.stderr
