"""Where each of a room's secrets is, and what its file holds (`docs/specs/plugins.md`)."""

from __future__ import annotations

import inspect
import json

import pytest

from core.workload import layout
from core.workload.spec import Refused
from tests.security.attacks import attack

TOKEN = "fixture-token-of-the-room-not-real"
ACCOUNT = "owner@example.test"
EXPIRY = "2031-01-02T03:04:05"
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/calendar.readonly"]
#: What hostd hands over for an `oauth` secret: a JSON document, never the refresh token or the client.
GRANT = json.dumps({"access_token": TOKEN, "scopes": SCOPES, "account": ACCOUNT, "expiry": EXPIRY})
#: The credentials file of the google-workspace server (`docs/specs/plugins.md`): placeholder client fields and no refresh token.
CREDENTIALS = (
    '{"token": "{{token}}", "refresh_token": null, "token_uri": "https://oauth2.googleapis.com/token", '
    '"client_id": "{{client_id}}", "client_secret": "{{client_secret}}", "scopes": {{scopes}}, "expiry": "{{expiry}}"}')
GOOGLE = layout.Place("google", "oauth", path="/tmp/creds/{{account}}.json", template=CREDENTIALS)


def files(delivery: layout.Delivery) -> dict[str, str]:
    return {f.path: f.content for f in delivery.files}


@attack("rt-43")
def test_a_template_renders_exactly_and_the_account_names_the_file():
    delivery = layout.render([GOOGLE], {"google": GRANT}, {})

    path = f"/tmp/creds/{ACCOUNT}.json"
    assert files(delivery) == {path: (
        f'{{"token": "{TOKEN}", "refresh_token": null, "token_uri": "https://oauth2.googleapis.com/token", '
        f'"client_id": "{layout.NOT_A_CLIENT}", "client_secret": "{layout.NOT_A_CLIENT}", '
        f'"scopes": {json.dumps(SCOPES)}, "expiry": "{EXPIRY}"}}')}
    assert json.loads(files(delivery)[path])["refresh_token"] is None, "the refresh token is not the room's to hold"
    assert delivery.exports == ()


def test_a_secret_with_no_layout_is_its_value_as_handed_at_run_secrets_slash_its_name():
    delivery = layout.render([], {"b": "value-b", "a": "value-a"}, {})

    assert [(f.path, f.content) for f in delivery.files] == [("/run/secrets/a", "value-a"), ("/run/secrets/b", "value-b")]


def test_a_raw_token_is_the_token_and_an_oauth_secret_with_no_template_is_its_access_token():
    delivery = layout.render([layout.Place("t", "token", path="/tmp/t", template="raw"), layout.Place("g", "oauth")],
                             {"t": TOKEN, "g": GRANT}, {})

    assert files(delivery) == {"/tmp/t": TOKEN, "/run/secrets/g": TOKEN}


def test_a_secret_with_a_variable_is_a_file_that_the_gate_exports_and_nothing_else_names_the_value():
    delivery = layout.render([layout.Place("pat", "token", var="API_TOKEN"), layout.Place("g", "oauth", var="GOOGLE_TOKEN",
                                                                                          path="/run/secrets/google.json")],
                             {"pat": TOKEN, "g": GRANT}, {})

    assert files(delivery)["/run/secrets/pat"] == TOKEN
    assert delivery.exports == (("GOOGLE_TOKEN", "/run/secrets/google.json"), ("API_TOKEN", "/run/secrets/pat")), (
        "exports follow the secrets' names")
    assert TOKEN not in repr(delivery) and TOKEN not in str(delivery.exports), "a value must not print with its layout"


def test_a_value_that_would_break_out_of_a_json_string_stays_inside_it():
    """A template is JSON: the fields are escaped as JSON string content, so a token or an account cannot add a key."""
    hostile = 'x","refresh_token":"stolen","y":"'
    account = ACCOUNT.replace("owner", "o")
    grant = json.dumps({"access_token": hostile, "scopes": ["a b"], "account": account, "expiry": EXPIRY})

    made = json.loads(files(layout.render([GOOGLE], {"google": grant}, {}))[f"/tmp/creds/{account}.json"])

    assert made["token"] == hostile and made["refresh_token"] is None and "y" not in made


def test_a_template_with_a_single_placeholder_per_field_still_renders_when_a_field_is_repeated():
    place = layout.Place("g", "oauth", path="/tmp/g.json", template='{"a": "{{token}}", "b": "{{token}}", "acct": "{{account}}"}')

    assert json.loads(files(layout.render([place], {"g": GRANT}, {}))["/tmp/g.json"]) == {"a": TOKEN, "b": TOKEN, "acct": ACCOUNT}


@attack("rt-43")
@pytest.mark.parametrize("path", [
    "/etc/passwd", "/etc/secrets/token", "/run/token", "/run/secretsx/token", "/runx/secrets/token", "/tmpx/token", "/tmp", "/tmp/",
    "/run/secrets", "/run/secrets/", "/", "token", "tmp/token", "//tmp/token", "/tmp//token", "/tmp/./token", "/tmp/a/../../etc/x",
    "/run/secrets/../../etc/x", "/tmp/../etc/x", "/proc/self/environ", "/dev/shm/token", "/home/app/.token", "/tmp/a b", "/tmp/a\nb",
    "/tmp/$(id)", "/tmp/`id`", "/tmp/a'b", '/tmp/a"b', "/tmp/a;b",
])
def test_a_path_outside_the_two_directories_refuses_whatever_the_secret(path):
    with pytest.raises(ValueError, match="path"):
        layout.Place.from_dict({"name": "t", "kind": "token", "path": path})
    with pytest.raises(Refused):
        layout.render([layout.Place("t", "token", path=path)], {"t": TOKEN}, {})


@pytest.mark.parametrize("path", ["/run/secrets/.ready", "/run/secrets/.exports"])
def test_a_secret_cannot_be_the_marker_the_gate_waits_for_or_the_list_it_reads(path):
    with pytest.raises(Refused, match="reserved|marker|gate"):
        layout.render([layout.Place("t", "token", path=path)], {"t": TOKEN}, {})


@attack("rt-43")
@pytest.mark.parametrize("account", ["../../etc/x@example.test", "a/b@example.test", "..", ".", "", "a b@example.test", "a\nb@example.test",
                                     "o@example.test/../../x", "x" * 300 + "@example.test"])
def test_an_account_that_would_choose_the_directory_refuses_and_the_text_names_no_value(account):
    grant = json.dumps({"access_token": TOKEN, "scopes": [], "account": account, "expiry": EXPIRY})

    with pytest.raises(Refused) as refused:
        layout.render([GOOGLE], {"google": grant}, {})

    assert TOKEN not in str(refused.value)
    assert not account or account not in str(refused.value)


def test_a_path_with_the_account_in_it_is_the_one_place_a_placeholder_may_stand_in_a_path():
    for path in ("/tmp/{{token}}", "/tmp/{{expiry}}.json", "/tmp/{{nothing}}", "/tmp/{account}", "/tmp/{{account}"):
        with pytest.raises(ValueError, match="path"):
            layout.Place.from_dict({"name": "g", "kind": "oauth", "path": path})
    assert layout.Place.from_dict({"name": "g", "kind": "oauth", "path": "/tmp/{{account}}/g.json"}).path == "/tmp/{{account}}/g.json"
    with pytest.raises(ValueError, match="path"):
        layout.Place.from_dict({"name": "t", "kind": "token", "path": "/tmp/{{account}}"})   # a token has no account


def test_two_secrets_cannot_share_a_file_or_a_variable_and_a_variable_cannot_be_a_proxy_setting():
    one = layout.Place("a", "token", path="/tmp/x", var="X")
    with pytest.raises(Refused, match="file"):
        layout.render([one, layout.Place("b", "token", path="/tmp/x")], {"a": "1", "b": "2"}, {})
    with pytest.raises(Refused, match="variable"):
        layout.render([one, layout.Place("b", "token", var="X")], {"a": "1", "b": "2"}, {})
    for var in ("HTTPS_PROXY", "https_proxy", "No_Proxy"):
        with pytest.raises(ValueError, match="var"):
            layout.Place.from_dict({"name": "a", "kind": "token", "var": var})
        with pytest.raises(Refused):
            layout.render([layout.Place("a", "token", var=var)], {"a": "1"}, {})


@pytest.mark.parametrize(("kind", "template"), [
    ("token", '{"t": "{{account}}"}'), ("token", '{"t": "{{scopes}}"}'), ("oauth", '{"t": "{{refresh_token}}"}'),
    ("oauth", '{"t": "{{ token }}"}'), ("oauth", '{"t": "{{token}"}'), ("oauth", "not json {{token}}"), ("oauth", '{"t": "{{}}"}'),
    ("oauth", "x" * 5000),
])
def test_a_template_names_the_fields_of_its_kind_and_is_json_once_they_are_filled(kind, template):
    with pytest.raises(ValueError, match="template"):
        layout.Place.from_dict({"name": "t", "kind": kind, "path": "/tmp/t", "template": template})


def test_a_layout_is_a_closed_shape_and_names_the_field_it_refuses_never_the_value():
    leak = "ghp_" + "AbC123-xyz" * 4
    for raw in ({"name": "t"}, {"name": "t", "kind": "cookie"}, {"name": "t", "kind": "token", "surprise": 1}, {"name": "T", "kind": "token"},
                {"name": leak, "kind": "token"}, {"name": "t", "kind": leak}, {"name": "t", "kind": "token", "var": leak},
                {"name": "t", "kind": "token", "path": leak}, {"name": "t", "kind": "token", "path": "/tmp/t", "template": leak}, "t", None):
        with pytest.raises(ValueError) as refused:
            layout.Place.from_dict(raw)
        assert leak not in str(refused.value)


def test_a_template_needs_a_path_to_be_the_content_of():
    with pytest.raises(ValueError, match="template"):
        layout.Place.from_dict({"name": "t", "kind": "token", "template": "raw"})


def test_a_layout_reads_back_to_the_layout_it_was_printed_from():
    for place in (GOOGLE, layout.Place("t", "token"), layout.Place("t", "token", var="API_TOKEN", path="/run/secrets/api", template="raw")):
        assert layout.Place.from_dict(place.to_dict()) == place


def test_the_places_of_a_hand_over_are_the_rooms_names_and_no_other():
    rows = [{"name": "a", "kind": "token", "var": "A_TOKEN"}]
    assert layout.places(rows, ("a", "b")) == (layout.Place("a", "token", var="A_TOKEN"),)
    for bad in ([{"name": "c", "kind": "token"}], rows + rows, "a", [None]):
        with pytest.raises(ValueError):
            layout.places(bad, ("a", "b"))


def test_an_oauth_secret_whose_answer_is_not_a_grant_refuses_naming_the_secret_and_not_the_answer():
    for answer in ("a typed token, not a grant", "[]", '{"access_token": 1}', '{"access_token": "x"}',
                   json.dumps({"access_token": TOKEN, "scopes": "gmail", "account": ACCOUNT, "expiry": EXPIRY})):
        with pytest.raises(Refused, match="google") as refused:
            layout.render([GOOGLE], {"google": answer}, {})
        assert "typed token" not in str(refused.value) and TOKEN not in str(refused.value)


def test_a_layout_for_a_secret_the_room_does_not_hold_refuses():
    with pytest.raises(Refused, match="does not hold"):
        layout.render([layout.Place("other", "token")], {"a": "1"}, {})


ENV = {"WIDGETS_USER": "{{account}}", "WIDGETS_REGION": "eu", "WIDGETS_LABEL": "mail for {{account}} only"}


def test_the_account_in_a_launch_env_value_is_the_grants_and_only_those_values_change():
    delivery = layout.render([GOOGLE], {"google": GRANT}, ENV)

    assert dict(delivery.env) == {"WIDGETS_USER": ACCOUNT, "WIDGETS_LABEL": f"mail for {ACCOUNT} only"}, (
        "the room's environment is the spec's with the account filled in, and a value with no placeholder is not this module's")
    assert layout.render([GOOGLE], {"google": GRANT}, {}).env == () and layout.render([], {}, {"A": "1"}).env == ()


@attack("rt-43")
@pytest.mark.parametrize("value", ["{{token}}", "{{client_secret}}", "{{scopes}}", "{{expiry}}", "{{ account }}", "{{}}", "{{Account}}",
                                   "{{account}} {{expiry}}", "{{account}}{{token}}"])
def test_a_launch_env_value_with_any_other_placeholder_refuses_naming_the_variable_and_nothing_else(value):
    with pytest.raises(Refused) as refused:
        layout.render([GOOGLE], {"google": GRANT}, {"WIDGETS_USER": f"x={value}"})
    assert "WIDGETS_USER" in str(refused.value) and TOKEN not in str(refused.value) and value not in str(refused.value)


def test_a_launch_env_value_with_the_account_refuses_when_no_grant_gives_one():
    other = json.dumps({"access_token": TOKEN + "2", "scopes": [], "account": "other@example.test", "expiry": EXPIRY})
    for places, values in (([layout.Place("t", "token")], {"t": TOKEN}), ([], {"a": "value"}),
                           ([GOOGLE, layout.Place("second", "oauth")], {"google": GRANT, "second": other})):
        with pytest.raises(Refused, match="WIDGETS_USER|account") as refused:
            layout.render(places, values, {"WIDGETS_USER": "{{account}}"})
        assert TOKEN not in str(refused.value) and ACCOUNT not in str(refused.value)
    same = layout.render([GOOGLE, layout.Place("second", "oauth")], {"google": GRANT, "second": GRANT}, {"WIDGETS_USER": "{{account}}"})
    assert dict(same.env) == {"WIDGETS_USER": ACCOUNT}, "two grants of one account are not ambiguous"


def test_an_install_room_that_holds_no_secret_keeps_the_placeholder_it_lists_tools_before_an_account_is_connected():
    assert layout.render([], {}, {"WIDGETS_USER": "{{account}}"}).env == ()
    with pytest.raises(Refused, match="WIDGETS_USER"):
        layout.render([], {}, {"WIDGETS_USER": "{{token}}"})   # but no other placeholder is let through, with or without a secret


@pytest.mark.parametrize("account", ["", "a b@example.test", "../x@example.test", "o@example.test\nX=1", "no-at-sign", "x" * 300 + "@example.test"])
def test_an_account_that_is_not_one_mailbox_name_is_not_put_in_the_environment(account):
    grant = json.dumps({"access_token": TOKEN, "scopes": [], "account": account, "expiry": EXPIRY})
    with pytest.raises(Refused) as refused:
        layout.render([layout.Place("google", "oauth")], {"google": grant}, {"WIDGETS_USER": "{{account}}"})
    assert "WIDGETS_USER" in str(refused.value) and TOKEN not in str(refused.value)


@attack("rt-43")
def test_a_grant_with_no_layout_row_gives_its_account_like_one_with_a_row():
    """The account is a fact of the grant, whether or not the spec laid it out."""
    env = {"WIDGETS_USER": "{{account}}", "WIDGETS_LABEL": "mail for {{account}}"}
    other = json.dumps({"access_token": TOKEN + "2", "scopes": [], "account": "other@example.test", "expiry": EXPIRY})

    assert dict(layout.render([], {"gmail": GRANT}, env).env) == {"WIDGETS_USER": ACCOUNT, "WIDGETS_LABEL": f"mail for {ACCOUNT}"}, (
        "a grant handed with no row was refused as 'no grant'")
    assert dict(layout.render([GOOGLE], {"google": GRANT, "gmail": GRANT}, env).env)["WIDGETS_USER"] == ACCOUNT
    for places, values in (([GOOGLE], {"google": GRANT, "gmail": other}), ([], {"gmail": GRANT, "mail": other})):
        with pytest.raises(Refused, match="WIDGETS_") as refused:
            layout.render(places, values, env)
        assert ACCOUNT not in str(refused.value) and "other@example.test" not in str(refused.value) and TOKEN not in str(refused.value), (
            "a row grant for one account beside a row-less one for another rendered the row's and nothing refused")
    bad = json.dumps({"access_token": TOKEN, "scopes": [], "account": "a b", "expiry": EXPIRY})
    with pytest.raises(Refused, match="WIDGETS_"):
        layout.render([], {"gmail": bad}, env)


def test_the_environment_is_an_argument_a_caller_cannot_forget():
    """A start that forgot it would run a room with `{{account}}` unrendered."""
    assert inspect.signature(layout.render).parameters["env"].default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        layout.render([], {})  # type: ignore[call-arg]


def test_a_grant_with_no_layout_row_is_held_to_the_closed_document_too():
    """A spec that records no layout (every spec before the install writes it) hands the grant over as the file's content."""
    sneaky = json.dumps({"access_token": TOKEN, "scopes": SCOPES, "account": ACCOUNT, "expiry": EXPIRY, "refresh_token": "1//refresh-not-real"})
    for answer in (sneaky, json.dumps({"access_token": TOKEN}), json.dumps({"access_token": TOKEN, "scopes": "x", "account": "", "expiry": EXPIRY})):
        with pytest.raises(Refused, match="gmail") as refused:
            layout.render([], {"gmail": answer}, {})
        assert "1//refresh-not-real" not in str(refused.value) and TOKEN not in str(refused.value)
    assert files(layout.render([], {"gmail": GRANT}, {})) == {"/run/secrets/gmail": GRANT}, "a whole grant is its text as handed"
    for typed in ('{"a": 1}', "[1]", "not json", "{", '"access_token"', ""):
        assert files(layout.render([], {"typed": typed}, {})) == {"/run/secrets/typed": typed}, "a typed value is not a grant"


def test_a_file_made_from_a_json_template_is_parsed_again_once_it_is_filled(monkeypatch):
    real = layout._fill
    monkeypatch.setattr(layout, "_fill", lambda template, fields: real(template, fields) + "}" if fields.get("token") == TOKEN else real(template, fields))
    with pytest.raises(Refused, match="google") as refused:
        layout.render([GOOGLE], {"google": GRANT}, {})
    assert TOKEN not in str(refused.value)
    assert layout.render([layout.Place("t", "token", path="/tmp/t", template='{"t": "{{token}}"}')], {"t": "another"}, {})


def test_an_expiry_may_end_in_z_and_may_carry_no_other_zone():
    z = json.dumps({"access_token": TOKEN, "scopes": [], "account": ACCOUNT, "expiry": EXPIRY + "Z"})
    assert json.loads(files(layout.render([GOOGLE], {"google": z}, {}))[f"/tmp/creds/{ACCOUNT}.json"])["expiry"] == EXPIRY + "Z"
    for expiry in (EXPIRY + "z", EXPIRY + "+00:00", EXPIRY + "ZZ", EXPIRY + " Z", "2031-01-02T03:04Z"):
        with pytest.raises(Refused):
            layout.render([GOOGLE], {"google": json.dumps({"access_token": TOKEN, "scopes": [], "account": ACCOUNT, "expiry": expiry})}, {})
