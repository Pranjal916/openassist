"""A plugin's title is its name as a person says it: capitalised words, and a brand spelt as its maker spells it."""

from core.plugins.app.pages import title_of


def test_a_title_capitalises_each_word_of_the_name():
    assert title_of("home-assistant") == "Home Assistant"
    assert title_of("uptime-kuma") == "Uptime Kuma"


def test_a_brand_is_spelt_as_its_maker_spells_it():
    assert title_of("github") == "GitHub"
    assert title_of("mcp-gitlab") == "MCP GitLab"


def test_the_browser_spells_a_plugin_the_way_the_server_does():
    """The page keeps its own copy of the brands for a slug the plugins list has no row for."""
    import re
    from pathlib import Path

    from core import types

    source = Path("frontend/src/kernel/lib/pluginName.ts").read_text(encoding="utf-8")
    body = re.search(r"const BRANDS: Record<string, string> = \{(.*?)\};", source, re.S).group(1)
    assert dict(re.findall(r"(\w+):\s*\"([^\"]+)\"", body)) == dict(types._PLUGIN_BRANDS)
