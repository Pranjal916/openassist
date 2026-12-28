"""`make build` and the image give byte-identical `app.css`: Tailwind scans `frontend/src` alone,
which is all the image's ui stage copies.
"""

from pathlib import Path

CSS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "index.css"


def test_the_stylesheet_scans_the_source_folder_alone():
    assert '@import "tailwindcss" source("./");' in CSS.read_text(encoding="utf-8").splitlines()
