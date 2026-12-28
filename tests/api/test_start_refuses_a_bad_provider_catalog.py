"""The door does not start on a provider catalog its closed reader refuses, and says which file and which key."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.security import admission
from tests.doubles import fresh_db


def test_a_provider_catalog_with_a_key_it_does_not_read_stops_the_start_naming_the_file_and_the_key(tmp_path, monkeypatch):
    catalog = tmp_path / "providers.json"
    catalog.write_text(json.dumps({"providers": [{"slug": "p", "wire": "openai-compat", "_note": "left over"}]}), encoding="utf-8")
    monkeypatch.setattr(admission, "catalog_path", lambda: catalog)
    db = tmp_path / "t.db"
    fresh_db(db).close()
    with pytest.raises(RuntimeError, match="will not start") as refused, TestClient(create_app(db)):
        pass
    assert str(catalog) in str(refused.value) and "`_note`" in str(refused.value)


def test_the_shipped_catalog_starts(tmp_path):
    db = tmp_path / "t.db"
    fresh_db(db).close()
    with TestClient(create_app(db)):
        pass
