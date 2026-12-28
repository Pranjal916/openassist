"""One canonical encoding and one hash of it, for everything that is sealed, ticketed or pinned in the plugin store."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from core.plugins.adapters import checked, policystore
from core.plugins.domain import canonical, toolspin
from core.workload.canonical import canonical as canonical_json, sha256_of
from core.plugins.domain.workload_spec import WorkloadSpec
from core.rooms.domain.image import request_id
from tests.plugins import widgets
from tests.plugins.conftest import GOLDEN, recorded_tools

REPO = Path(__file__).resolve().parents[2]
#: Worked out apart from the code under test, by hand: the keys sorted, no space, the sha256 of those bytes.
VALUE = {"b": [1, {"d": 2, "c": 3}], "a": "é"}
TEXT = '{"a":"\\u00e9","b":[1,{"c":3,"d":2}]}'
DIGEST = hashlib.sha256(TEXT.encode()).hexdigest()
GOLDEN_PIN = "9cd093274bf10d692303ec7d13de28003844515c3db1cc911175d12c3e9a5e99"


def test_the_encoding_is_sorted_keys_no_whitespace_and_the_hash_is_of_those_bytes():
    assert canonical_json(VALUE) == TEXT and sha256_of(VALUE) == DIGEST
    assert sha256_of(dict(reversed(list(VALUE.items())))) == DIGEST, "the order a value was typed in is not part of it"


def test_the_seal_of_a_spec_the_source_digest_the_stores_seal_and_the_tools_pin_are_that_one_encoding():
    spec = widgets.spec()
    body = spec.to_dict()
    del body["identity"]["digest"]
    assert canonical.seal(spec).identity.digest == sha256_of(body)
    assert checked.source_digest(widgets.entry_dict()) == sha256_of(widgets.entry_dict())
    assert policystore.seal(VALUE)[1] == DIGEST
    pairs = toolspin.tool_pins(recorded_tools())
    assert toolspin.tools_pin(pairs) == GOLDEN_PIN == sha256_of([{"name": n, "sha256": h} for n, h in pairs])


def test_the_recorded_workload_is_intact_and_one_edited_by_a_byte_is_not():
    raw = json.loads((GOLDEN / "sealed-workload.json").read_text(encoding="utf-8"))
    spec = WorkloadSpec.from_dict(raw)
    assert canonical.intact(spec) and canonical.seal(spec).identity.digest == spec.identity.digest
    edited = WorkloadSpec.from_dict({**raw, "caveat": raw["caveat"] + "."})
    assert not canonical.intact(edited)


def test_a_build_is_recorded_under_the_digest_of_its_ref_and_extra_pins_and_nothing_else():
    one = request_id("workspace-mcp==2.2.1", ("pysocks==1.7.1",))
    assert one == sha256_of({"ref": "workspace-mcp==2.2.1", "extra": ["pysocks==1.7.1"]})
    assert len({one, request_id("workspace-mcp==2.2.1", ()), request_id("workspace-mcp==2.2.2", ("pysocks==1.7.1",)),
                request_id("workspace-mcp==2.2.1", ("pysocks==1.7.2",))}) == 4


def test_nothing_above_the_domain_is_imported_by_the_module_the_broker_checks_a_spec_with():
    """The broker is below `core.tools` in the layers, and nothing in `core.tools` may leak into it."""
    probe = (f"import sys; sys.path.insert(0, {str(REPO)!r}); import core.plugins.domain.canonical\n"
             "bad = sorted(m for m in sys.modules if m.startswith(('core.tools', 'core.security', 'core.api', 'hostd')))\n"
             "print(bad)\n")
    done = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]", done.stdout
