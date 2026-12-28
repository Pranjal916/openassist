"""The standing-grants client: a refusal names the gateway without echoing its credential."""

import pytest

from core.security import standing_grants


def test_an_unreachable_gateway_is_named_without_its_userinfo(monkeypatch):
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", "https://user:s3cret@localhost:1")
    with pytest.raises(standing_grants.GrantsUnavailable) as caught:
        standing_grants._call("GET", "/grants", None, 0.01)
    assert "s3cret" not in str(caught.value)
    assert "localhost:1" in str(caught.value)
