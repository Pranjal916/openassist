"""The policy merge, in two languages."""
from __future__ import annotations

import json
from pathlib import Path

FIXTURE = (Path(__file__).resolve().parents[2] / "gateway" / "testdata"
           / "policy-merge.json")


def _point_rails_at(monkeypatch, tmp_path, *, base_ask: bool = True) -> dict:
    """Write the fixture's two files and point rails at them."""
    from core.security import rails

    fixture = json.loads(FIXTURE.read_text())
    base = tmp_path / "policy.json"
    overlay = tmp_path / "policy-overlay.json"
    if base_ask:
        base.write_text(fixture["base_json"])
    else:
        doc = json.loads(fixture["base_json"])
        doc.pop("ask")
        base.write_text(json.dumps(doc))
    overlay.write_text(fixture["overlay_json"])
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(base))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(overlay))
    rails.forget()
    return fixture


def test_ask_posture_reads_the_overlay_block_alone(monkeypatch, tmp_path):
    from core.security import rails

    fixture = _point_rails_at(monkeypatch, tmp_path, base_ask=False)
    want_ask = fixture["want"]["ask"]
    for family, posture in want_ask.items():
        assert rails.ask_posture(family) == posture, (
            f"ask_posture({family!r}) answered from somewhere other than the overlay block")
    # The overlay's block has no `write`, so the answer is the default.
    assert "write" not in want_ask
    assert rails.ask_posture("write") == "ask"


def test_a_shipped_policy_carrying_an_ask_block_is_refused_naming_it(monkeypatch, tmp_path):
    """The Python half of the gateway's refusal: `Policy.Ask` is `json:"-"`, so a base file carrying `ask` does not load at all."""
    from core.security import rails

    _point_rails_at(monkeypatch, tmp_path, base_ask=True)
    ok, error, _ = rails.file_health()
    assert not ok and '"ask"' in (error or ""), (
        f"file_health on a base carrying an ask block answered ok={ok}, error={error!r}")
    assert rails.effective()[0] == {}, "a refused base still handed out its rails"
    assert [rails.ask_posture(f) for f in ("read", "write")] == ["deny", "deny"]
    assert rails.ask_posture("spend", default="allow") == "deny"

    _point_rails_at(monkeypatch, tmp_path, base_ask=False)
    _, error, _ = rails.file_health()
    assert '"ask"' not in (error or ""), f"the base without an ask block was refused: {error}"
    assert rails.effective()[0].get("namespaces"), "the control base did not load"
    assert [rails.ask_posture(f) for f in ("read", "write")] == ["deny", "ask"]


def test_effective_digest_matches_fixture(monkeypatch, tmp_path):
    """The digest rule both sides claim in their comments."""
    from core.security import rails

    fixture = _point_rails_at(monkeypatch, tmp_path)
    base = tmp_path / "policy.json"
    overlay = tmp_path / "policy-overlay.json"
    assert rails._sha_of(base.read_bytes(), overlay.read_bytes()) == fixture["want_digest"]


def test_the_overlays_accepted_skills_are_answered_apart_from_the_shipped_list(monkeypatch, tmp_path):
    """`skills` in the overlay: the exact pins the owner accepted (`core/skills/grants.py`)."""
    from core.security import rails

    fixture = _point_rails_at(monkeypatch, tmp_path, base_ask=False)
    want = fixture["want"]["accepted_skills"]
    assert sorted(rails.accepted_skills()) == sorted(want)
    assert not set(want) & set(rails.granted_skills())
    name, _, sha = want[0].partition("@sha256:")
    assert rails.accepts_skill(name, sha) and not rails.accepts_skill(name, "cd" * 32)
    assert not rails.grants_skill(name), "an accepted pin is not a grant by plain name"


def test_an_overlay_with_any_skill_entry_that_is_not_an_exact_pin_grants_no_skill(monkeypatch, tmp_path):
    """The gateway refuses such an overlay outright (`TestAnOverlaySkillThatIsNotAnExactPinIsRefused`)."""
    from core.security import rails

    good = "tidy-inbox@sha256:" + "ab" * 32
    overlay = tmp_path / "policy-overlay.json"
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(overlay))
    for bad in ("*", "tidy-inbox", "Tidy@sha256:" + "ab" * 32, "x" * 65 + "@sha256:" + "ab" * 32, 7):
        overlay.write_text(json.dumps({"skills": [good, bad]}))
        rails.forget()
        assert rails.accepted_skills() == frozenset(), bad
    overlay.write_text(json.dumps({"skills": [good]}))
    assert rails.accepted_skills() == {good}


VECTORS = Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "overlay-skill-vectors.json"


def test_the_shared_overlay_vectors_grant_what_the_gateway_loads_and_never_more(monkeypatch, tmp_path):
    """The same hostile overlays `TestTheSharedOverlayVectorsLoadAsTheyWant` loads in the gateway."""
    import base64

    from core.security import rails

    vectors = json.loads(VECTORS.read_text(encoding="utf-8"))["vectors"]
    assert len(vectors) >= 50
    overlay = tmp_path / "policy-overlay.json"
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(overlay))
    wrong = []
    for vector in vectors:
        overlay.write_bytes(base64.b64decode(vector["overlay_b64"]))
        rails.forget()
        want = vector.get("python", vector["want"])
        expected = frozenset() if want == "refused" else frozenset(want)
        if rails.accepted_skills() != expected:
            wrong.append((vector["name"], sorted(rails.accepted_skills()), want))
        if vector["want"] != "refused":
            assert rails.accepted_skills() <= frozenset(vector["want"]), f"{vector['name']}: Python granted more than the gateway loads"
    assert wrong == []
