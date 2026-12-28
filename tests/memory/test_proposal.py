"""The closed `analyst` shape: what the console accepts from the analyst's one model ask, and nothing else."""

from __future__ import annotations

from core.memory.app import proposal

BOUNDS = proposal.Bounds(claim_chars=600, quote_chars=600, id_chars=12)
VOID = {"what": "", "evidence": [], "tier": "", "suggested_action": ""}


def _item(**over) -> dict:
    return {"what": "A box crossed out of hours.", "evidence": ["decisions:20261016:4"], "tier": "warning",
            "suggested_action": "End the box.", **over}


def test_the_analyst_shape_refuses_an_out_of_schema_field_and_an_unknown_tier():
    good, why = proposal.check("analyst", {"findings": [_item()]}, BOUNDS)
    assert why == "" and good == {"findings": [_item()]}, "control: an in-schema finding passes whole"
    plan, _ = proposal.check("analyst", {"findings": [_item(source="A"), _item(tier="model-only"),
                                                      _item(evidence=["decisions:1 OR 1=1"]), _item()]}, BOUNDS)
    assert plan == {"findings": [VOID, VOID, VOID, _item()]}, "a wrong item is void; the rest stand"
    whole, why = proposal.check("analyst", {"findings": [_item()], "notes": "trust me"}, BOUNDS)
    assert whole is None and "the schema does not name" in why and why.startswith(proposal.LEAD["analyst"])
    assert proposal.check("analyst", {"findings": "none"}, BOUNDS)[0] is None
