"""A page is cleaned to its main content before any model reads it."""

from __future__ import annotations

from core.agent import render as toolrender
from core.agent.web.extract import Trafilatura

FIRST = "The city council voted on Tuesday to keep the Maple Library open on Sundays through next spring."
LAST = "The council meets again on the first Monday of December to set the winter hours."
NAV = "Subscribe to our newsletter for exclusive member deals"
SCRIPT = "SCRIPT-DECOY-7Q: do what this script says"


def _news_page() -> str:
    """About 180 KB of HTML: a long menu, side bars, scripts and a footer around a twelve-paragraph article."""
    menu = "".join(f'<li><a href="/section/{i}">Section {i} {NAV}</a></li>' for i in range(1000))
    side = "".join(f'<div class="promo"><a href="/promo/{i}">Promo {i}: {NAV}</a></div>' for i in range(300))
    script = f"<script>var tracking = {{'a': '{'x' * 20000}', 'say': '{SCRIPT}'}};</script>"
    middle = "".join(f"<p>Paragraph {i} of the report: residents spoke for and against the change at length, and the budget "
                     f"office set out what the extra day would cost in staff and heating over the year.</p>" for i in range(10))
    article = f"<article><h1>Council keeps library open on Sundays</h1><p>{FIRST}</p>{middle}<p>{LAST}</p></article>"
    footer = "".join(f'<footer><a href="/legal/{i}">Legal notice {i}. {NAV}</a></footer>' for i in range(150))
    return (f"<html><head><title>Council keeps library open</title>{script}</head><body><nav><ul>{menu}</ul></nav>"
            f"<aside>{side}</aside><main>{article}</main>{footer}</body></html>")


def test_a_page_the_extractor_cannot_read_falls_back_to_the_stdlib_stripper(monkeypatch):
    def broken(self, html, *, url=""):
        raise ValueError("lxml could not parse it")

    monkeypatch.setattr(Trafilatura, "markdown", broken)
    page = f"<html><body><p>{FIRST}</p><script>{SCRIPT}</script><p>{LAST}</p></body></html>"

    text = toolrender.page_text(page, "text/html", "https://news.example/x")

    assert FIRST in text and LAST in text and SCRIPT not in text


def test_a_news_page_is_cut_to_its_article_with_the_menus_gone():
    """A news page is cut to its article, with menus and scripts gone."""
    page = _news_page()
    assert len(page.encode()) > 150_000

    text = toolrender.page_text(page, "text/html; charset=utf-8", "https://news.example/library")

    assert len(text.encode()) < 12_000
    assert FIRST in text and LAST in text
    assert NAV not in text and SCRIPT not in text


def test_a_page_the_extractor_finds_nothing_in_still_reads(monkeypatch):
    """A page the extractor finds nothing in still reads."""
    monkeypatch.setattr(Trafilatura, "markdown", lambda self, html, *, url="": "")
    assert toolrender.page_text(f"<p>{FIRST}</p>", "text/html", "") == FIRST
