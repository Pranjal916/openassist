"""`core.clients.hostd._require_bearer()`: a refusal made in THIS process, before any request leaves it."""

from __future__ import annotations

import pytest

from core.clients import hostd as hostd_client


@pytest.fixture(autouse=True)
def _no_bearer_anywhere(monkeypatch):
    """The ambient state a real process would have if nothing had enrolled a token and no
    turn capability was in flight — the two sources `_token()` reads."""
    monkeypatch.delenv("OPENASSIST_HOST_ADAPTER_TOKEN", raising=False)
    monkeypatch.setattr(hostd_client, "_bearer_override", None)


def _opener_that_must_not_be_reached(*_a, **_k):
    raise AssertionError("fetch_json reached the network with no bearer to send")


def test_require_bearer_refuses_before_any_request():
    with pytest.raises(hostd_client.HostdRefused) as excinfo:
        hostd_client._require_bearer()
    assert excinfo.value.status == 0, "a local refusal never claims an HTTP status"
    assert "no turn capability is in flight" in str(excinfo.value)
    assert "no standing bearer" in str(excinfo.value)


def test_fetch_json_never_opens_a_socket_with_no_bearer():
    with pytest.raises(hostd_client.HostdRefused) as excinfo:
        hostd_client.fetch_json("/v1/connect/status", opener=_opener_that_must_not_be_reached)
    assert excinfo.value.status == 0


def test_a_standing_bearer_is_enough(monkeypatch):
    """The refusal fires only when BOTH sources are empty — a standing token already satisfies `_require_bearer()`."""
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "t-not-a-real-secret")
    assert hostd_client._require_bearer() == "t-not-a-real-secret"


def test_a_capability_in_flight_is_enough(monkeypatch):
    monkeypatch.setattr(hostd_client, "_bearer_override", lambda: "a-capability-not-real")
    assert hostd_client._require_bearer() == "a-capability-not-real"


def _unreachable(*_a, **_k):
    import urllib.error
    raise urllib.error.URLError("connection refused")


def test_unreachable_remedy_starts_a_new_sentence_with_a_capital(monkeypatch):
    monkeypatch.setattr(hostd_client, "_bearer_override", lambda: "t")
    with pytest.raises(hostd_client.HostdUnavailable) as excinfo:
        hostd_client.fetch_json("/v1/connect/status", opener=_unreachable)
    assert ". The vault service (hostd) is not running" in str(excinfo.value)


def _hung(*_a, **_k):
    raise TimeoutError("timed out")


@pytest.mark.parametrize("opener", [_unreachable, _hung])
def test_a_channels_failure_names_the_channels_service_not_the_vault(opener):
    with pytest.raises(hostd_client.HostdUnavailable) as excinfo:
        hostd_client.fetch_json("/v1/channels", base="http://channels.test:9", opener=opener)
    said = str(excinfo.value)
    assert "channels service" in said and "http://channels.test:9" in said
    assert "hostd" not in said and "vault" not in said


def test_a_channels_refusal_names_the_channels_service_not_hostd():
    """An HTTP 4xx/5xx from the channels service is that service's answer, never hostd's."""
    import io
    import urllib.error

    def refused(*_a, **_k):
        raise urllib.error.HTTPError("http://channels.test:9/v1/channels", 503, "busy", {}, io.BytesIO(b'{"detail": {"message": "busy"}}'))

    with pytest.raises(hostd_client.HostdRefused) as excinfo:
        hostd_client.fetch_json("/v1/channels", base="http://channels.test:9", opener=refused)
    assert str(excinfo.value).startswith("The channels service answered 503") and "hostd" not in str(excinfo.value)
