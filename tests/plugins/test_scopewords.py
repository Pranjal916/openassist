"""An OAuth scope list is said in words on the install card's Can line, and the exact scopes stay on the card."""

from __future__ import annotations

from core.plugins.domain import scopewords
from core.plugins.domain.scopewords import plain, use_line

G = "https://www.googleapis.com/auth/"


def test_the_google_workspace_scopes_are_read_draft_and_send_mail_and_read_calendar():
    scopes = [f"{G}gmail.readonly", f"{G}gmail.compose", f"{G}gmail.send", f"{G}calendar.readonly"]
    assert plain(scopes) == "read, draft and send mail; read calendar"
    line = use_line("google", scopes)
    assert line == "use google as you: read, draft and send mail; read calendar"
    assert "https://" not in line and "googleapis" not in line, "no raw scope URL in the headline sentence"


def test_the_wider_scope_is_said_alone():
    assert plain([f"{G}calendar.readonly", f"{G}calendar.events"]) == "read and edit calendar"
    assert plain([f"{G}gmail.readonly", f"{G}gmail.modify"]) == "read and change mail"


def test_a_scope_the_table_does_not_know_is_never_dropped():
    assert plain(["issues:write", f"{G}gmail.readonly"]) == "read mail; issues:write"
    assert plain([f"{G}gmail.readonly", f"{G}something.new", f"{G}other.new"]) == "read mail; 2 more permissions it names"
    assert plain([f"{G}something.new"]) is None, "nothing known: the caller prints the list as it is"


def test_a_list_the_table_knows_nothing_of_is_printed_as_it_is():
    assert use_line("widgets", ["issues:write", "repo:read"]) == "use widgets as you, with issues:write, repo:read"
    assert use_line("widgets", ["write"], as_well=True) == "use widgets as you, with write as well"


def test_an_update_says_what_it_adds_in_words_too():
    assert use_line("google", [f"{G}gmail.send"], as_well=True) == "use google as you: send mail as well"


def test_a_verb_the_order_does_not_know_is_said_after_the_known_ones_and_never_raises(monkeypatch):
    monkeypatch.setattr(scopewords, "_known", lambda: {"a": ("mail", "archive"), "b": ("mail", "send"), "c": ("mail", "read")})
    assert plain(["a", "b", "c"]) == "read, send and archive mail"


def test_the_manifests_are_read_once_per_directory(tmp_path, monkeypatch):
    from core.plugins.connectors import manifest

    reads = []
    monkeypatch.setattr(manifest, "load_all", lambda: reads.append(1) or ())
    scopewords._read.cache_clear()
    monkeypatch.setattr(manifest, "manifest_dir", lambda: tmp_path)
    plain(["x"])
    plain(["x"])
    assert reads == [1]
    monkeypatch.setattr(manifest, "manifest_dir", lambda: tmp_path / "other")
    plain(["x"])
    assert reads == [1, 1], "a test that points the manifests elsewhere reads those"
    scopewords._read.cache_clear()
