"""The look prefs are a closed set, and the page shell stamps what was saved into both served pages. The theme is not one of them: each browser keeps its own."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db

AUTH = {"Authorization": "Bearer chrome-token"}
VALID = [("density", "compact"), ("motion", "reduced")]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "chrome-token")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return TestClient(create_app(path))


@pytest.mark.parametrize("key,bad", [("density", "tight"), ("motion", "none"), ("motion", ["reduced"])])
def test_put_layout_refuses_a_density_or_motion_outside_the_closed_set(client, key, bad):
    got = client.put("/api/v1/ui/layout", headers=AUTH, json={key: bad})
    assert got.status_code == 400
    assert got.json()["error"] == "bad_layout" and key in got.json()["detail"]
    assert key not in client.get("/api/v1/ui/layout", headers=AUTH).json()


@pytest.mark.parametrize("key,value", VALID)
def test_each_valid_chrome_value_is_accepted_and_stamped_into_app_and_sign_in(client, key, value):
    assert client.put("/api/v1/ui/layout", headers=AUTH, json={key: value}).status_code == 200
    assert f'data-{key}="{value}"' in client.get("/app", headers=AUTH).text
    stranger = TestClient(client.app).get("/app").text
    assert f'data-{key}="{value}"' in stranger


@pytest.mark.parametrize("value", ["light", "dark", "system", None])
def test_the_server_keeps_no_theme_whatever_it_is_asked_to_keep(client, value):
    """One tap on a laptop used to recolour a phone whose OS was dark, and the sign-in page stayed dark under a light system."""
    got = client.put("/api/v1/ui/layout", headers=AUTH, json={"theme": value})
    assert got.status_code == 400
    assert got.json()["error"] == "bad_layout" and "theme" in got.json()["detail"]
    assert "theme" not in client.get("/api/v1/ui/layout", headers=AUTH).json()


def test_a_theme_an_older_build_left_is_neither_served_nor_stamped(client, tmp_path):
    from core.db import migrate as migrations

    with migrations.connect(tmp_path / "openassist.db") as conn:
        conn.execute("INSERT OR REPLACE INTO ui_prefs (key, json, updated_ms) VALUES ('theme', '\"dark\"', 1)")
        conn.commit()
    assert "theme" not in client.get("/api/v1/ui/layout", headers=AUTH).json()
    for page in (client.get("/app", headers=AUTH).text, TestClient(client.app).get("/app").text):
        assert "data-theme" not in page.split("<script>")[0], "the page is not stamped with the instance's theme"


def test_both_pages_put_the_browsers_own_theme_on_html_before_the_stylesheet(client):
    """The shell and the sign-in page carry the one line that reads the browser's saved theme, ahead of the first stylesheet, so there is no flash."""
    from core.views.surfaces.chrome import THEME_KEY, THEME_SCRIPT

    for page in (client.get("/app", headers=AUTH).text, TestClient(client.app).get("/app").text):
        assert THEME_SCRIPT in page
        assert page.index(THEME_SCRIPT) < page.index("<link rel=stylesheet"), "the theme is set before anything is painted"
    assert THEME_KEY in THEME_SCRIPT and "localStorage" in THEME_SCRIPT


def test_null_is_the_default_and_other_keys_are_unchanged(client):
    client.put("/api/v1/ui/layout", headers=AUTH, json={"density": "compact"})
    assert client.put("/api/v1/ui/layout", headers=AUTH,
                      json={"density": None, "panels": ["a"]}).status_code == 200
    assert "data-density" not in client.get("/app", headers=AUTH).text


def test_the_shell_stamps_the_avatar_beside_the_name(client):
    assert '"avatar": "mark"' in client.get("/app", headers=AUTH).text
    client.put("/api/v1/settings", headers=AUTH,
               json={"values": {"assistant.avatar": "initial", "assistant.name": "Ada"}})
    text = client.get("/app", headers=AUTH).text
    assert '{"name": "Ada", "avatar": "initial"}' in text


def test_the_sign_in_page_says_what_a_password_reset_does_and_does_not_promise_nothing_else_changes():
    """A reset rotates the salt: every browser is signed out (`core/api/v1/account.change_password`, and the CLI says so). The page said 'nothing else changes'."""
    from core.views.surfaces import ui

    page = ui.sign_in_page()
    assert "signs out every browser" in page
    assert "nothing else changes" not in page
    assert "openassist account password" in page, "the command is still one tap away"


def test_the_sign_in_page_gives_a_reset_command_that_runs_on_the_host_and_says_the_name_is_not_an_email():
    """`docker compose exec` needs the stack's own env files and fails from anywhere else."""
    from core.views.surfaces import ui

    page = ui.sign_in_page()
    assert "docker compose exec" not in page
    assert 'printf %s "$NEW_PASSWORD" | docker exec -i openassist-console-1 openassist account password' in page
    assert "<label for=username>Username (not your email)</label>" in page


def test_the_sign_in_page_says_a_blank_box_at_the_box_before_anything_is_sent():
    """An empty submit used to reach the server and come back as a refusal that could not say which box was empty."""
    from core.views.surfaces import ui

    for page in (ui.sign_in_page(), ui.sign_in_page(setup=True)):
        script = page[page.index("<script>"):]
        for says in ("Enter your username.", "Enter your password."):
            assert script.index(says) < script.index("fetch(form.getAttribute"), says
        assert 'box.type === "password" ? box.value === "" : !box.value.trim()' in script
    assert "Type the password again." in ui.sign_in_page(setup=True)
