from core.util.plural import plural


def test_a_count_and_its_noun():
    assert plural(1, "claim") == "1 claim"
    assert plural(0, "claim") == "0 claims"
    assert plural(2, "claim") == "2 claims"


def test_a_noun_that_does_not_take_an_s_names_its_plural():
    assert plural(1, "query", "queries") == "1 query"
    assert plural(3, "query", "queries") == "3 queries"
