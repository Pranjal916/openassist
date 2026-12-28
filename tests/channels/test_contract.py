"""The channel contract suite (`tests/channels/contract.py`), run over every adapter that has a harness."""

from __future__ import annotations

import importlib

import pytest

from core.channels.registry import CHANNELS, ChannelRow
from tests.channels.contract import ChannelContract
from tests.channels.loopback_harness import LoopbackHarness


def harnesses(rows: tuple[ChannelRow, ...]) -> dict[str, type]:
    """platform -> its harness class, from each row's `harness` (`module:Class`), plus loopback. A row that names none, or one that does not
    import, is refused naming the row and the line to add."""
    found: dict[str, type] = {}
    for row in rows:
        module, _, name = row.harness.partition(":")
        if not module or not name:
            raise LookupError(f"the {row.platform!r} channel row has no harness: add harness=\"tests.channels.{row.platform}_harness:"
                              f"{row.title.replace(' ', '')}Harness\" to its row in core/channels/registry.py and write that harness")
        try:
            found[row.platform] = getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError) as exc:
            raise LookupError(f"the {row.platform!r} channel row's harness {row.harness!r} does not import ({type(exc).__name__}): "
                              f"write it, or fix harness= in core/channels/registry.py") from None
    return {**found, "loopback": LoopbackHarness}


HARNESSES = harnesses(CHANNELS)


@pytest.fixture(params=sorted(HARNESSES))
def harness(request):
    return HARNESSES[request.param]()


class TestChannelContract(ChannelContract):
    pass
