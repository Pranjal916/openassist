"""The plugin store as the Go sentinel's loader test reads it: `gateway/internal/policy/testdata/plugins/widgets`."""

from __future__ import annotations

from pathlib import Path

from core.plugins.adapters.policystore import PolicyStore
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import Direction
from tests.plugins import widgets

GOLDEN = Path(__file__).resolve().parents[2] / "gateway" / "internal" / "policy" / "testdata" / "plugins"


def test_the_store_the_sentinels_loader_reads_is_what_the_consoles_writer_writes(tmp_path):
    PolicyStore(tmp_path).install(widgets.spec(), widgets.golden_tools(), Settings.from_dict(widgets.SETTINGS), rev=None)
    for file in ("spec", "tools", "settings"):
        written, golden = tmp_path / "widgets" / f"{file}.json", GOLDEN / "widgets" / f"{file}.json"
        assert written.read_bytes() == golden.read_bytes(), (
            f"{golden} is not what PolicyStore.install writes for tests/plugins/widgets.py (spec, golden_tools, SETTINGS): write it "
            f"again with `uv run python -m tests.plugins.widgets gateway/internal/policy/testdata/plugins`, and commit the result")


def test_the_console_reads_the_store_the_sentinel_reads_whole_and_with_a_direction_for_every_tool():
    plugin = PolicyStore(GOLDEN).read("widgets")
    assert plugin is not None
    assert dict(plugin.spec.directions or ()) == {"get_me": Direction.READ, "create_issue": Direction.SEND, "search_code": Direction.READ}
