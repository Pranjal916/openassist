"""The one door to a consent flow: the Settings sign-in."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlencode

import pytest

from core.clients import hostd
from core.plugins.connectors import consent
from tests.security.attacks import attack

API = "https://www.googleapis.com/auth/"
GOOGLE = (API + "gmail.readonly", API + "gmail.compose", API + "gmail.send", API + "calendar.readonly")
CALLBACK = "http://console.example/api/v1/connect/callback"
ROOT = Path(__file__).resolve().parents[2]


def link(scopes, **more) -> str:
    return "https://accounts.example/consent?" + urlencode({"client_id": "c", "scope": " ".join(scopes), "state": "s", **more})


class Hostd:
    """`connector_start`: remembers who asked, and answers a link that asks Google for `scopes`."""

    def __init__(self, scopes=GOOGLE, answer=None) -> None:
        self.scopes, self.answer, self.asked, self.named = scopes, answer, [], []

    def __call__(self, slug, *, redirect_uri="", scopes=None):
        self.asked.append((slug, redirect_uri))
        self.named.append(scopes)
        return self.answer if self.answer is not None else {"slug": slug, "url": link(self.scopes if scopes is None else scopes), "expires_in_s": 600.0}


def test_a_link_that_asks_for_the_cards_scopes_and_no_others_is_handed_back_whatever_their_order():
    asking = Hostd(tuple(reversed(GOOGLE)))
    began = consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=asking)
    assert began == consent.Began(link(tuple(reversed(GOOGLE))), 600)
    assert asking.asked == [("google", CALLBACK)]


@attack("rt-43")
@pytest.mark.parametrize(("asks", "says"), [
    (GOOGLE + (API + "drive.readonly",), "drive.readonly"),                 # a scope the card never showed
    (GOOGLE[:2], "calendar.readonly"),                                      # one the card showed and the link left out
    ((), "calendar.readonly"),                                              # no scope parameter at all
    (("gmail.readonly", "gmail.compose", "gmail.send", "calendar.readonly"), "gmail.readonly"),    # a different spelling is a different scope
])
def test_a_link_whose_scopes_are_not_the_cards_is_withheld_and_says_which_differ(asks, says):
    with pytest.raises(consent.ConsentError, match=re.escape(says)) as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=Hostd(asks))
    assert raised.value.code == "link_differs" and "accounts.example" not in str(raised.value), "the withheld link was printed"


def test_a_flow_for_part_of_the_card_asks_hostd_for_that_part_and_hands_back_a_link_that_asks_for_exactly_it():
    part = (GOOGLE[0], GOOGLE[3])
    asking = Hostd()
    began = consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, scopes=part, start=asking)
    assert began == consent.Began(link(part), 600) and asking.named == [list(part)]
    whole = Hostd()
    consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=whole)
    assert whole.named == [None], "a flow for the whole card names no scopes: a hostd on the last release answers it as before"


@attack("rt-43")
@pytest.mark.parametrize("scopes", [GOOGLE + (API + "drive.readonly",), (GOOGLE[0], API + "gmail.modify"), ()])
def test_a_flow_for_more_than_the_card_showed_or_for_nothing_never_troubles_hostd(scopes):
    asking = Hostd()
    with pytest.raises(consent.ConsentError) as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, scopes=scopes, start=asking)
    assert raised.value.code == "scopes_beyond_card" and asking.asked == []


def test_a_link_for_the_whole_card_is_withheld_when_part_of_it_was_asked():
    """A hostd that does not know the `scopes` field answers the whole card: the owner chose less, so that link is not handed out."""
    with pytest.raises(consent.ConsentError, match="gmail.send") as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, scopes=GOOGLE[:2], start=Hostd(answer={"slug": "google", "url": link(GOOGLE), "expires_in_s": 600}))
    assert raised.value.code == "link_differs"


def test_a_card_that_is_not_the_consent_any_more_never_troubles_hostd():
    asking = Hostd()
    with pytest.raises(consent.ConsentError, match="calendar.readonly") as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE[:2], start=asking)
    assert raised.value.code == "card_differs" and asking.asked == []


def test_a_name_with_no_consent_never_troubles_hostd():
    asking = Hostd()
    with pytest.raises(consent.ConsentError) as raised:
        consent.begin("no-such-consent", redirect_uri=CALLBACK, start=asking)
    assert raised.value.code == "no_such_consent" and asking.asked == []


def test_a_consent_started_with_no_card_is_held_to_its_manifest_the_same_way():
    assert consent.begin("google", redirect_uri=CALLBACK, start=Hostd(GOOGLE)).expires_in_s == 600
    with pytest.raises(consent.ConsentError, match="calendar.readonly") as raised:
        consent.begin("google", redirect_uri=CALLBACK, start=Hostd(GOOGLE[:2]))
    assert raised.value.code == "link_differs"


@pytest.mark.parametrize("more", [{"include_granted_scopes": "true"}, {"include_granted_scopes": "false"}])
def test_a_link_that_asks_google_to_carry_earlier_grants_along_is_withheld_even_with_the_cards_scopes(more):
    """The scopes alone are the card's, but that parameter is how a grant grows past them: a hostd on another release must not send it."""
    answer = {"slug": "google", "url": link(GOOGLE, **more), "expires_in_s": 600.0}
    with pytest.raises(consent.ConsentError, match="include_granted_scopes") as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=Hostd(answer=answer))
    assert raised.value.code == "link_differs" and "accounts.example" not in str(raised.value)


@pytest.mark.parametrize("answer", [[], "no", {"slug": "google"}, {"url": 7}, {"url": ""}, {"url": "https://accounts.example/consent"}])
def test_an_answer_that_is_not_a_consent_link_is_withheld(answer):
    with pytest.raises(consent.ConsentError) as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=Hostd(answer=answer))
    assert raised.value.code in ("not_a_link", "link_differs")


@pytest.mark.parametrize("url", ["http://[::1/consent?scope=x", "https://[bad host/consent?scope=x"])
def test_a_link_the_url_parser_cannot_read_is_withheld_not_raised_as_a_value_error(url):
    """`urlsplit` raises `ValueError` on a bracket it cannot close; the door's contract is `ConsentError` or hostd's own errors, never a 500."""
    with pytest.raises(consent.ConsentError) as raised:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=Hostd(answer={"slug": "google", "url": url, "expires_in_s": 600}))
    assert raised.value.code == "not_a_link" and url not in str(raised.value), "the withheld link was printed"


@pytest.mark.parametrize("raised", [hostd.HostdRefused("hostd refused", status=503, detail={"error": "no_oauth_client"}),
                                    hostd.HostdUnavailable("hostd is not running")])
def test_what_hostd_refuses_and_its_silence_travel_unchanged(raised):
    def start(slug, *, redirect_uri="", scopes=None):
        raise raised

    with pytest.raises(type(raised)) as caught:
        consent.begin("google", redirect_uri=CALLBACK, card=GOOGLE, start=start)
    assert caught.value is raised


def test_nothing_but_the_door_asks_hostd_to_start_a_consent_flow():
    """Two doors had been written, each reading the consent's scopes on its own, one of them unchecked."""
    named = sorted(str(path.relative_to(ROOT)) for path in (ROOT / "core").rglob("*.py")
                   if re.search(r"\bconnector_start\b", path.read_text(encoding="utf-8")))
    assert named == ["core/clients/hostd.py", "core/plugins/connectors/consent.py"]
    pathed = sorted(str(path.relative_to(ROOT)) for path in (ROOT / "core").rglob("*.py")
                    if re.search(r"/v1/connect/[^\n\"']*start", path.read_text(encoding="utf-8")))
    # `core/security/presence.py` names the door's own route as a key of its route table (rt-31); it calls nothing.
    assert pathed == ["core/clients/hostd.py", "core/security/presence.py"]
