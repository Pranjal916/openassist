"""The ranker behind `tool_search` (`core/tools/bm25.py`): BM25 from the standard library, and the rule that a hit holds the query's rarest matching word."""

from __future__ import annotations

import ast
import sys
from collections import Counter
from pathlib import Path

from core.tools import bm25

SOURCE = Path(bm25.__file__)


def index(**docs: tuple[str, str]) -> bm25.Index:
    """key -> (own text, holder's text)."""
    return bm25.Index({key: (bm25.weighted((own, 1)), bm25.weighted((holder, 1))) for key, (own, holder) in docs.items()})


def test_it_is_the_standard_library_alone():
    imported = {(node.module or "").split(".")[0] for node in ast.walk(ast.parse(SOURCE.read_text())) if isinstance(node, ast.ImportFrom)}
    imported |= {alias.name.split(".")[0] for node in ast.walk(ast.parse(SOURCE.read_text())) if isinstance(node, ast.Import) for alias in node.names}
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, f"{sorted(imported - set(sys.stdlib_module_names))} is not the standard library"


def test_words_split_at_underscores_and_camel_case_and_a_plural_finds_its_singular():
    assert bm25.tokens("gmail_search_Messages, listIssues") == ["gmail", "search", "message", "list", "issue"]


def test_a_hit_holds_the_rarest_word_of_the_query_however_many_common_ones_it_has():
    found = index(
        read=("search read get list messages", ""), find=("search get list files", ""), cal=("search get list events calendar", ""),
        other=("search list get notes", ""),
    ).search("search get list calendar")
    assert found.hits == ["cal"], "`calendar` is held by one document; the three that hold only `search get list` are not hits"


def test_a_word_no_document_holds_is_not_the_rarest_it_is_ignored():
    found = index(a=("search mail", ""), b=("search files", "")).search("search zebra files")
    assert found.hits == ["b"], "`zebra` matches nothing; `files` is the rarest word that matches"


def test_a_query_with_no_word_in_the_index_finds_nothing():
    assert index(a=("search mail", "")).search("zebra") == bm25.Result([], [])
    assert bm25.Index({}).search("anything") == bm25.Result([], [])


def test_a_word_keeps_its_combining_marks_whether_the_script_needs_them_or_the_text_was_decomposed():
    import unicodedata

    assert bm25.tokens("ปฏิทิน หนังสือ") == ["ปฏิทิน", "หนังสือ"], "Thai vowel signs and tone marks are inside the word"
    assert bm25.tokens(unicodedata.normalize("NFD", "événements à Paris")) == bm25.tokens("événements à Paris") == ["événement", "à", "pari"]
    assert bm25.tokens("ｇｍａｉｌ　ｓｅａｒｃｈ") == ["gmail", "search"], "a full-width letter is its plain self"
    assert bm25.tokens("\u0301 e\u0301") == ["é"], "a mark with nothing to attach to is no word"


def test_a_query_in_a_decomposed_spelling_finds_a_description_in_the_composed_one():
    import unicodedata

    found = index(a=("Liste des événements du calendrier", ""), b=("Supprimer un fichier", "")).search(unicodedata.normalize("NFD", "événements"))
    assert found.hits == ["a"]
    assert index(a=("हिन्दी में कैलेंडर की घटनाएँ दिखाएँ", ""), b=("फ़ाइल हटाएँ", "")).search("कैलेंडर").hits == ["a"]


def test_a_document_that_matched_through_its_holder_alone_is_an_outer_match_and_not_a_hit():
    found = index(accounts=("list accounts", "Ledger books net worth"), flows=("list flows", "Ledger books net worth")).search("net worth")
    assert found.hits == [] and found.outer == ["accounts", "flows"]


def test_one_own_word_makes_a_hit_and_the_better_match_ranks_first():
    found = index(
        weak=("list the things you own and a calendar", "Calendar"),
        strong=("calendar events", "Calendar"),
        plain=("list files", "Calendar"),
    ).search("calendar")
    assert found.hits == ["strong", "weak"] and found.outer == ["plain"]


def test_a_name_counts_more_than_a_word_in_the_description():
    docs = {"by_name": (bm25.weighted(("fork", 3), ("clone it", 1)), Counter()), "by_text": (bm25.weighted(("clone", 3), ("fork it", 1)), Counter())}
    assert bm25.Index(docs).search("fork").hits == ["by_name", "by_text"]
