"""A test here that starts a run leaves no thread behind it; see `threads_end_with_the_test`."""

import pytest


@pytest.fixture(autouse=True)
def _threads_end_with_the_test(threads_end_with_the_test):
    yield
