"""The browser tab's icon is the logo the app draws."""
from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core.views.surfaces import ui

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "core" / "ui" / "static"
BRAND = STATIC / "brand"
FAVICON = BRAND / "favicon.svg"
MARK_TSX = (ROOT / "frontend" / "src" / "kernel" / "ui" / "Mark.tsx").read_text(encoding="utf-8")
INDEX_HTML = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
TOKENS = (STATIC / "tokens.css").read_text(encoding="utf-8")
SVG = "{http://www.w3.org/2000/svg}"
GEOMETRY = ("x", "y", "width", "height", "rx")


def _attrs(tag: str) -> dict[str, str]:
    return dict(re.findall(r'([\w-]+)="([^"]*)"', tag))


def _geometry(attrs: dict[str, str]) -> tuple[str, ...]:
    return tuple(attrs[k] for k in GEOMETRY)


def _mark_rects() -> dict[str, tuple[str, ...]]:
    """The frame and the pane as the live `<Mark>` draws them."""
    out = {}
    for name in ("frame", "pane"):
        tag = re.search(rf'<rect className="oa-{name}"[^>]*/>', MARK_TSX)
        assert tag, f"Mark.tsx no longer draws `oa-{name}` as a <rect>"
        out[name] = _geometry(_attrs(tag.group(0)))
    return out


def _svg_rects(path: Path) -> list[tuple[str, ...]]:
    """Every rect of an SVG that has a position: the tile behind a mark has none."""
    root = ET.fromstring(path.read_text(encoding="utf-8"))
    return [_geometry(r.attrib) for r in root.iter(f"{SVG}rect") if "x" in r.attrib]


def _heads() -> dict[str, str]:
    return {"frontend/index.html": INDEX_HTML,
            "the shell (ui.page)": ui.page(env="dev"),
            "the sign-in page": ui.sign_in_page(env="dev")}


def _icon_links(head: str) -> list[dict[str, str]]:
    links = [_attrs(re.sub(r'(\w+)=([^\s"\'>]+)', r'\1="\2"', t)) for t in re.findall(r"<link\b[^>]*>", head)]
    return [a for a in links if a.get("rel") in ("icon", "apple-touch-icon")]


def test_the_favicon_draws_the_marks_frame_and_pane():
    mark = _mark_rects()
    assert _svg_rects(FAVICON) == [mark["frame"], mark["pane"]]


def test_every_master_in_brand_draws_the_same_two_rectangles():
    mark = _mark_rects()
    drawn = [p for p in sorted(BRAND.glob("*.svg")) if _svg_rects(p)]
    assert {p.name for p in drawn} >= {"favicon.svg", "mark.svg", "mark-dark.svg", "app-icon.svg", "app-icon-small.svg"}
    for path in drawn:
        assert _svg_rects(path) == [mark["frame"], mark["pane"]], f"{path.name} is not the Window of Mark.tsx"


def test_the_sign_in_pages_inline_mark_is_the_same_drawing():
    mark = _mark_rects()
    page = ui.sign_in_page(env="dev")
    for name in ("frame", "pane"):
        tag = re.search(rf'<rect class="{name}"[^>]*/>', page)
        assert tag, f"the sign-in page no longer draws the {name}"
        assert _geometry(_attrs(tag.group(0))) == mark[name]


def _favicon_css() -> str:
    return "".join(ET.fromstring(FAVICON.read_text(encoding="utf-8")).find(f"{SVG}style").itertext())


def _token(block: str, name: str) -> str:
    found = re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", block)
    assert found, f"tokens.css has no --{name} here"
    return found.group(1).upper()


def test_the_favicon_wears_the_tokens_in_light_and_dark():
    """Ink is `--fg` and the lit pane `--brand`, as `.oa-mark` paints them; the dark set is the one under the media query."""
    css = _favicon_css()
    light_css, dark_css = css.split("@media (prefers-color-scheme: dark)")
    dark_block = TOKENS.split("@media (prefers-color-scheme: dark)", 1)[1]
    for scheme, tokens, styles in (("light", TOKENS, light_css), ("dark", dark_block, dark_css)):
        assert re.search(rf"\.frame[^}}]*stroke:\s*{_token(tokens, 'fg')}", styles, re.I), f"the {scheme} ink is not --fg"
        assert re.search(rf"\.pane[^}}]*fill:\s*{_token(tokens, 'brand')}", styles, re.I), f"the {scheme} pane is not --brand"


def test_the_favicon_survives_sixteen_pixels():
    """The stroke is the mark's thickest rung (the one it wears at 16px) and, with the viewBox cropped to the frame, it lands on more than a pixel and a half."""
    rung = re.search(r"const strokeOf = \(size: number\) => \(size <= 16 \? ([\d.]+) :", MARK_TSX)
    assert rung, "Mark.tsx no longer has a stroke ladder whose first rung is the 16px one"
    stroke = float(re.search(r"stroke-width:\s*([\d.]+)", _favicon_css()).group(1))
    assert stroke == float(rung.group(1))
    root = ET.fromstring(FAVICON.read_text(encoding="utf-8"))
    px = 16 / float(root.attrib["viewBox"].split()[2])
    pane = float(_mark_rects()["pane"][2])
    assert stroke * px >= 1.5 and pane * px >= 4, "frame or pane thinner than the tab can draw"
    for effect in ("<image", "filter", "opacity", "gradient"):
        assert effect not in FAVICON.read_text(encoding="utf-8"), f"the favicon uses {effect}, which a 16px tab smears"


@pytest.mark.parametrize("name", sorted(_heads()))
def test_every_page_head_links_the_same_icons_and_each_exists(name):
    reference = _icon_links(INDEX_HTML)
    links = _icon_links(_heads()[name])
    assert links == reference, f"{name} carries other icon links than frontend/index.html"
    svg = [a for a in links if a.get("type") == "image/svg+xml"]
    assert [a["href"] for a in svg] == ["/app/static/brand/favicon.svg"], "the SVG favicon is the one drawn from the mark"
    for a in links:
        assert a["href"].startswith("/app/static/")
        assert (STATIC / a["href"].removeprefix("/app/static/")).is_file(), f"{a['href']} does not exist"


def test_the_png_fallbacks_are_the_size_they_say():
    for a in _icon_links(INDEX_HTML):
        if not a["href"].endswith(".png"):
            continue
        header = (STATIC / a["href"].removeprefix("/app/static/")).read_bytes()[:24]
        width, height = struct.unpack(">II", header[16:24])
        want = a.get("sizes", "180x180" if a["rel"] == "apple-touch-icon" else "")
        assert f"{width}x{height}" == want, f"{a['href']} is {width}x{height}, the link says {want}"
