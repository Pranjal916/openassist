"""The wire contract tests start runs (`runbus.launch`, the chat route) and join their threads, like
tests/loop.
"""

import pytest


@pytest.fixture(autouse=True)
def _the_wire_contract_joins_its_threads(request):
    if request.node.module.__name__.rsplit(".", 1)[-1] == "test_wire_contract":
        request.getfixturevalue("threads_end_with_the_test")
    yield
