"""The journey override keeps the stub's first-token deadline at 5 s for both services that read it."""
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "deploy" / "journey.py"


def test_stub_deadline_untouched():
    text = (SRC.parent / "journey.override.yml").read_text()
    assert text.count('OPENASSIST_FIRST_TOKEN_S: "5"') == 2
