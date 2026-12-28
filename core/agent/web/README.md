# core.web

A fetched page made fit for the reader model (`core/agent/pagereader.py`): its main content as markdown, so a local reader reads
the article and not the menus. The agent holds no key and has no route out (wall 1), so a parser bug here reaches nothing.

- `ports.py` — `Extractor.markdown(html, url)`: the main content, links and tables kept; "" for none; may raise.
- `adapters/extract.py` — `Trafilatura`, over trafilatura 2.x (Apache-2.0, `config/vendors.json`): no fetch of its own, the page's
  title and date in a metadata header.

- `cache.py` — `PAGES`: the gateway's answer for each page a chat fetched in the last 15 minutes, in memory, 20 pages at most.
  `core/agent/toolbox._fetch` reads a kept page again with no fetch, but asks the sentinel about the call all the same
  (`gateway_client.authorize`); a run in no chat, and a call carrying a tap, keep and reuse nothing.

The caller is `core/agent/render.py` (`page_text`): an extractor that answers nothing or raises leaves the page to the stdlib
stripper there, and the injection scan (`core/security/pagewords.py`) reads both texts.

**Tests:** `tests/agent/test_page_extract.py`, `tests/agent/test_page_cache.py`.
